"""Settings for the holo workbench, blueprint mode and the knowledge graph (team f)."""

SCHEMA = {
    "workbench": {
        "search_roots": (list, ["~"], "Folders searched for 3D model files (STL, OBJ, GLB, GLTF) you name by voice."),
        "max_depth": (int, 4, "How many folders deep the model search goes."),
        "max_mb": (int, 30, "Largest model file the workbench will load, in megabytes."),
    },
    "blueprint": {
        "folder": (str, "~/Documents/Rose/blueprints", "Where saved blueprints (.mmd and .md) go."),
        "direction": (str, "LR", "Flowchart direction for new blueprints: LR (left to right) or TD (top down)."),
    },
    "knowledge": {
        "folders": (list, ["~/code", "~/projects"], "Folders with your git repos for the knowledge graph."),
        "max_nodes": (int, 300, "Most items drawn on the knowledge map."),
        "include_notes": (bool, True, "Include Rose's journal, meeting notes and indexed notes in the map."),
    },
}
