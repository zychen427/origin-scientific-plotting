"""Publish a new output only after its writer has finished successfully."""
from contextlib import contextmanager
import os
from pathlib import Path
from tempfile import TemporaryDirectory


def require_new_outputs(paths):
    """Reject known destination conflicts before starting a batch."""
    for path in paths:
        if os.path.lexists(path):
            raise ValueError(f"Output destination already exists: {path}.")


@contextmanager
def new_output_file(destination):
    """Stage beside the destination and publish with no replacement."""
    target = Path(os.path.abspath(destination))
    require_new_outputs([destination])
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="origin-output-", dir=target.parent) as workspace:
        staged = Path(workspace) / target.name
        yield str(staged)
        if not staged.is_file():
            raise ValueError(f"Output file was not created: {destination}.")
        if staged.stat().st_size == 0:
            raise ValueError(f"Origin produced an empty file: {destination}.")
        try:
            if os.name == "nt":
                os.rename(staged, target)
            else:
                # Origin is Windows-only. This keeps tests on other hosts no-clobber.
                os.link(staged, target)
        except FileExistsError as exc:
            raise ValueError(f"Output destination already exists: {destination}.") from exc
