# Meshno Knowledge Graph Explorer

[Open the interactive explorer](graph.html). Open the HTML directly in a browser or visit [the local explorer](http://127.0.0.1:5173/graph.html) while Vite is running.

## Data and access

This read-only snapshot contains 28 records and 60 stored relationships from a fresh run of the [Atlas seed](src/temporal_graph_memory/dashboard.py) in an isolated FalkorDB graph. It shows the selected record and its immediate neighbors. Edge arrows follow the stored direction. Search covers the whole snapshot.

Quarantined claim values were removed before export. The explorer works offline without a model API key. For raw alternatives, authorized reviewers can use the existing dashboard under its configured REST authentication. A live seeded Atlas entity has its own ID.

## Jury walkthrough

1. Select **postgres** in the overview. Follow **DERIVED_FROM** to **service-catalog**, then follow its incoming relationship back to the claim.
2. Follow **CONFLICTS_WITH** to the withheld database claim. Inspect its **QUARANTINED** status and follow **DERIVED_FROM** to **deployment-report**. To review both raw alternatives, open **Conflict queue** for an open Atlas dispute in the [live dashboard](http://127.0.0.1:5173/).
3. Search for **3.10** and select the claim. Inspect its validity interval and the incoming **RETIRES** edge from **3.11**. Follow the incoming **DEPENDS_ON 0.9** edge to **Build team**, marked **NEEDS_RECOMPUTE**. Follow the incoming **DEPENDS_ON 0.5** edge to **Platform team**, marked **UNCERTAIN**.
4. Drag the background to pan, use the wheel or buttons to zoom, and choose **Atlas overview** to return.
