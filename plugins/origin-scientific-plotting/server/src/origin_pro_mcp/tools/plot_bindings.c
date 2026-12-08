#include <Origin.h>
#pragma labtalk(1)
void opmReadPlotBinding(string graphName, int layerIndex, int plotIndex)
{
    GraphPage graph(graphName);
    GraphLayer layer = graph.Layers(layerIndex);
    DataPlot plot = layer.DataPlots(plotIndex);
    if (!plot.IsValid()) { LT_set_str("opmBindingResult$", "invalid"); return; }
    XYRange range;
    if (!plot.GetDataRange(range)) { LT_set_str("opmBindingResult$", "no-range"); return; }
    string y, x, error, discardY, discardX;
    if (!range.GetDatasetNames(y, x)) { LT_set_str("opmBindingResult$", "no-data"); return; }
    range.GetDatasetNames(discardY, discardX, error);
    int first = -1, last = -1;
    string rows;
    if (plot.GetRange(first, last) && first >= 0 && last >= first)
        rows.Format("%d|%d", first + 1, last + 1);
    LT_set_str("opmBindingResult$", x + "|" + y + "|" + error + "|" + rows);
}


static bool opmGetPlottedXY(string graphName, int plotIndex, vector &x, vector &y)
{
    GraphPage graph(graphName);
    if (!graph.IsValid()) return false;
    GraphLayer layer = graph.Layers(0);
    if (!layer.IsValid()) return false;
    DataPlot plot = layer.DataPlots(plotIndex);
    if (!plot.IsValid()) return false;
    XYRange range;
    return plot.GetDataRange(range) && range.GetData(y, x) && x.GetSize() == y.GetSize();
}

#pragma labtalk(1)
void opmLegendPoints(string graphName, int plotIndex,
                     double leftFrom, double leftTo, double rightFrom, double rightTo,
                     double topFrom, double topTo, double bottomFrom, double bottomTo)
{
    LT_set_str("opmLegendPoints$", "unavailable");
    vector y, x;
    if (!opmGetPlottedXY(graphName, plotIndex, x, y)) return;

    int topRight = 0, topLeft = 0, bottomRight = 0, bottomLeft = 0;
    for (int row = 0; row < x.GetSize(); ++row)
    {
        double xp = x[row], yp = y[row];
        if (xp == NANUM || yp == NANUM) continue;
        bool left = leftFrom <= xp && xp <= leftTo;
        bool right = rightFrom <= xp && xp <= rightTo;
        bool top = topFrom <= yp && yp <= topTo;
        bool bottom = bottomFrom <= yp && yp <= bottomTo;
        if (right && top) ++topRight;
        if (left && top) ++topLeft;
        if (right && bottom) ++bottomRight;
        if (left && bottom) ++bottomLeft;
    }
    string result;
    result.Format("%d|%d|%d|%d", topRight, topLeft, bottomRight, bottomLeft);
    LT_set_str("opmLegendPoints$", result);
}

#pragma labtalk(1)
void opmAxisExtent(string graphName, int plotIndex, int yAxis, int positiveOnly)
{
    LT_set_str("opmAxisExtent$", "unavailable");
    vector y, x;
    if (!opmGetPlottedXY(graphName, plotIndex, x, y)) return;
    bool found = false;
    double lowest = 0, highest = 0;
    for (int row = 0; row < x.GetSize(); ++row)
    {
        if (x[row] == NANUM || y[row] == NANUM) continue;
        double value = yAxis ? y[row] : x[row];
        if (positiveOnly && value <= 0) continue;
        if (!found || value < lowest) lowest = value;
        if (!found || value > highest) highest = value;
        found = true;
    }
    if (!found)
    {
        LT_set_str("opmAxisExtent$", "empty");
        return;
    }
    string result;
    result.Format("%.17g|%.17g", lowest, highest);
    LT_set_str("opmAxisExtent$", result);
}
