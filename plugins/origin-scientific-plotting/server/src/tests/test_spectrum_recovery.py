"""Recovery tests with file-backed substitutes for the Origin operations."""
from contextlib import ExitStack
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from origin_pro_mcp.tools import spectrum_batch as batch


class SpectrumRecoveryTests(TestCase):
    def setUp(self):
        with ExitStack() as resources:
            self.root = Path(resources.enter_context(TemporaryDirectory()))
            self.out = self.root / "out"
            self.state_file = self.out / "batch.json"
            (self.root / "data.csv").write_text("x,y,x,y\n100,1,100,2\n101,2,101,3\n")
            self.manifest = self.root / "manifest.json"
            self.manifest.write_text(json.dumps({
                "source": "data.csv", "start_row": 2, "output_dir": "out", "plot": "line",
                "groups": [{"label": "A", "mz_col": 1, "intensity_col": 2},
                           {"label": "B", "mz_col": 3, "intensity_col": 4}],
            }))
            self.group = resources.enter_context(patch.object(
                batch, "_group", side_effect=lambda index, *_args, **_kwargs: {
                    "index": index, "graph": f"Graph{index}",
                }))
            self.verify = resources.enter_context(patch.object(batch, "_verified_project"))
            self.load = resources.enter_context(patch.object(batch, "load_project"))
            resources.enter_context(patch.object(batch, "_require_clean_project"))
            self.remembered = resources.enter_context(patch.object(
                batch, "get_remembered_project_path", return_value=None))
            self.new_project = resources.enter_context(patch.object(batch, "new_project"))
            resources.enter_context(patch.object(batch, "_publish_exports"))
            self.save = resources.enter_context(patch.object(
                batch, "save_project_checkpoint",
                side_effect=lambda path: Path(path).write_bytes(Path(path).name.encode())))
            self.addCleanup(resources.pop_all().close)

    def journal(self):
        return json.loads(self.state_file.read_text(encoding="utf-8"))

    def run_batch(self, resume=False):
        return json.loads(batch.run_spectrum_batch(str(self.manifest), resume=resume))

    def test_first_checkpoint_readback_failure_resumes_without_recreating_group(self):
        self.verify.side_effect = [RuntimeError("injected readback error"), None, None]
        with self.assertRaisesRegex(RuntimeError, "injected readback error"):
            self.run_batch()
        failed = self.journal()
        self.assertIsNone(failed["project"])
        self.assertEqual(failed["groups"], [])
        self.assertEqual(len(failed["pending_project"]["groups"]), 1)
        self.run_batch(resume=True)
        self.assertEqual([call.args[0] for call in self.group.call_args_list], [0, 1])
        self.assertTrue(self.journal()["final_project"])
        self.assertEqual(self.journal()["status"], "complete")

    def test_final_readback_failure_keeps_previous_commit_and_recovers_final_file(self):
        self.verify.side_effect = [None, RuntimeError("final readback error"), None, None]
        with self.assertRaisesRegex(RuntimeError, "final readback error"):
            self.run_batch()
        failed = self.journal()
        target = self.out / "spectra.opju"
        before = (batch.file_digest(target), target.stat().st_mtime_ns)
        self.assertEqual(len(failed["groups"]), 1)
        self.assertTrue((self.out / failed["project"]["file"]).is_file())
        self.assertEqual(failed["pending_project"]["sha256"], before[0])
        self.run_batch(resume=True)
        self.run_batch(resume=True)
        self.assertEqual(self.group.call_count, 2)
        self.assertEqual(self.save.call_count, 2)
        self.assertEqual((batch.file_digest(target), target.stat().st_mtime_ns), before)

    def test_journal_write_failure_leaves_uncommitted_unique_candidate(self):
        save_state = batch._save_state
        failed_once = False

        def fail_first_pending(path, state):
            nonlocal failed_once
            if "pending_project" in state and not failed_once:
                failed_once = True
                raise OSError("journal unavailable")
            save_state(path, state)

        with patch.object(batch, "_save_state", side_effect=fail_first_pending):
            with self.assertRaisesRegex(OSError, "journal unavailable"):
                self.run_batch()
        orphan, = self.out.glob("checkpoint-001-*.opju")
        before = (batch.file_digest(orphan), orphan.stat().st_mtime_ns)
        self.assertNotIn("pending_project", self.journal())
        self.run_batch(resume=True)
        self.assertEqual((batch.file_digest(orphan), orphan.stat().st_mtime_ns), before)

    def test_same_named_external_file_and_pending_candidate_are_both_preserved(self):
        def conflict(src, dest):
            Path(dest).write_bytes(Path(src).read_bytes())
            raise FileExistsError("concurrent external write")

        with patch.object(batch.os, "rename", side_effect=conflict):
            with self.assertRaises(FileExistsError):
                self.run_batch()
        pending = self.journal()["pending_project"]
        external = self.out / "spectra.opju"
        candidate = self.out / pending["file"]
        before = [(batch.file_digest(path), path.stat().st_mtime_ns) for path in (external, candidate)]
        with self.assertRaisesRegex(FileExistsError, "Unverified project"):
            self.run_batch(resume=True)
        self.assertEqual([(batch.file_digest(path), path.stat().st_mtime_ns)
                          for path in (external, candidate)], before)

    def test_resumes_legacy_checkpoint_filename(self):
        self.verify.side_effect = [RuntimeError("stop at first prepare"), None, None]
        with self.assertRaises(RuntimeError):
            self.run_batch()
        failed = self.journal()
        pending = failed.pop("pending_project")
        legacy = self.out / "checkpoint-001.opju"
        (self.out / pending["file"]).rename(legacy)
        failed["project"] = {"file": legacy.name, "sha256": pending["sha256"]}
        failed["groups"] = pending["groups"]
        batch._save_state(self.state_file, failed)
        self.run_batch(resume=True)
        self.assertTrue(self.journal()["final_project"])

    def test_final_candidate_is_closed_before_rename_on_windows(self):
        def save(path):
            Path(path).write_bytes(b"project")
            self.remembered.return_value = path
        self.save.side_effect = save
        self.run_batch()
        self.new_project.assert_called_once_with(replace_current=True)
        self.assertEqual((self.out / "spectra.opju").read_bytes(), b"project")

    def test_existing_lock_refuses_recovery_without_touching_files(self):
        self.out.mkdir()
        lock = self.out / "batch.lock"
        lock.write_bytes(b"pid=123\n")
        self.state_file.write_bytes(b"original journal")
        with self.assertRaisesRegex(RuntimeError, "batch.lock"):
            self.run_batch(resume=True)
        self.assertEqual(lock.read_bytes(), b"pid=123\n")
        self.assertEqual(self.state_file.read_bytes(), b"original journal")
