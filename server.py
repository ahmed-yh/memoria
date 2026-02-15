"""
MemoraOS API Server
Flask-based REST API that bridges the MemoraOS backend to the React frontend.
"""

import sys
import os
import json
from datetime import datetime
from flask import Flask, request, jsonify
from flask_cors import CORS

# Setup path
current_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(current_dir)
sys.path.insert(0, parent_dir)

from memora_os.core.graph import GraphStorage
from memora_os.core.trace import TraceLogger

app = Flask(__name__)
CORS(app, resources={r"/api/*": {"origins": ["http://localhost:5173", "http://127.0.0.1:5173"]}})  # Explicit CORS

# Shared instances
graph_storage = GraphStorage()
trace_logger = TraceLogger()

# Chat history file
CHAT_HISTORY_PATH = os.path.join(current_dir, "data", "chat_history.json")

# ============================================================
# GRAPH ENDPOINTS
# ============================================================

@app.route("/api/graph", methods=["GET"])
def get_graph():
    """
    Returns all graph nodes and edges for the orbital visualization.
    Combines data from graph.json (knowledge graph) and trace.json (events).
    """
    # Reload fresh data
    graph = GraphStorage()
    trace_path = os.path.join(current_dir, "data", "trace.json")

    nodes = []
    edges = []

    # 1. Build nodes from graph.json
    for node_id, data in graph.graph.nodes(data=True):
        nodes.append({
            "id": node_id,
            "type": data.get("type", "UNKNOWN"),
            "label": data.get("label", ""),
            "name": data.get("name", "") or data.get("primary_entity", ""),
            "summary": data.get("summary", ""),
            "timestamp": data.get("timestamp", ""),
            "event_type": data.get("event_type", ""),
            "layer": data.get("layer", ""),
            "source": data.get("source", ""),
        })

    # 2. Build edges from graph.json
    for src, tgt, data in graph.graph.edges(data=True):
        edges.append({
            "source": src,
            "target": tgt,
            "relation": data.get("relation", "RELATED"),
        })

    # 3. If graph is empty, build from trace.json
    if len(nodes) == 0:
        nodes, edges = _build_graph_from_trace(trace_path)

    return jsonify({"nodes": nodes, "edges": edges})


def _build_graph_from_trace(trace_path):
    """
    Build graph nodes and edges from trace.json when graph.json is empty.
    Groups events by context_tags to create category nodes.
    """
    nodes = []
    edges = []

    if not os.path.exists(trace_path):
        return nodes, edges

    with open(trace_path, "r") as f:
        traces = json.load(f)

    # Central node
    nodes.append({
        "id": "you",
        "type": "CENTRAL",
        "label": "You",
        "name": "You",
        "summary": "",
        "timestamp": "",
        "event_type": "",
        "layer": "CORE",
        "source": "",
    })

    # Track categories and their events
    categories = {}
    all_events = []

    for i, trace in enumerate(traces):
        details = trace.get("details", {})
        tags = details.get("context_tags", [])
        event_type = details.get("event_type", "Unknown")
        primary_entity = details.get("primary_entity", "")
        summary = details.get("content_summary", "")
        entities = details.get("entities", {})
        action_items = details.get("action_items", [])
        sentiment = details.get("sentiment", "neutral")
        timestamp = trace.get("timestamp", "")

        if not primary_entity and not summary:
            continue

        event_id = f"event_{i}"
        all_events.append({
            "id": event_id,
            "type": "EVENT",
            "label": event_type,
            "name": primary_entity or f"Event {i}",
            "summary": summary,
            "timestamp": timestamp,
            "event_type": event_type,
            "layer": "QUICK",
            "source": trace.get("agent", ""),
            "entities": entities,
            "action_items": action_items,
            "sentiment": sentiment,
            "context_tags": tags,
        })

        # Collect events per category
        for tag in tags:
            if tag not in categories:
                categories[tag] = []
            categories[tag].append(event_id)

    # If no categories found, create a default
    if not categories and all_events:
        categories["General"] = [e["id"] for e in all_events]

    # Create category nodes
    for cat_name, event_ids in categories.items():
        cat_id = f"category_{cat_name.lower().replace(' ', '_')}"
        nodes.append({
            "id": cat_id,
            "type": "CATEGORY",
            "label": cat_name,
            "name": cat_name,
            "summary": f"{len(event_ids)} events",
            "timestamp": "",
            "event_type": "",
            "layer": "CORE",
            "source": "",
            "notifications": len(event_ids),
        })
        # Edge from center to category
        edges.append({
            "source": "you",
            "target": cat_id,
            "relation": "HAS_CATEGORY",
        })

    # Add event nodes and link to categories
    for event in all_events:
        nodes.append(event)
        for tag in event.get("context_tags", []):
            cat_id = f"category_{tag.lower().replace(' ', '_')}"
            edges.append({
                "source": cat_id,
                "target": event["id"],
                "relation": "CONTAINS",
            })

        # Add entity nodes from each event
        entities = event.get("entities", {})
        for entity_type, entity_list in entities.items():
            for entity_name in entity_list:
                if entity_name and entity_name != "N/A":
                    entity_id = f"entity_{entity_name.lower().replace(' ', '_').replace('.', '')}"
                    # Check if entity node already exists
                    if not any(n["id"] == entity_id for n in nodes):
                        nodes.append({
                            "id": entity_id,
                            "type": "ENTITY",
                            "label": entity_type.upper(),
                            "name": entity_name,
                            "summary": "",
                            "timestamp": "",
                            "event_type": "",
                            "layer": "CORE",
                            "source": "",
                        })
                    edges.append({
                        "source": event["id"],
                        "target": entity_id,
                        "relation": "MENTIONS",
                    })

    return nodes, edges


# ============================================================
# CATEGORY / CONTEXT PANEL ENDPOINTS
# ============================================================

@app.route("/api/graph/categories", methods=["GET"])
def get_categories():
    """
    Returns category summaries with executive data for the context panel.
    Optionally filter by ?name=Work
    """
    trace_path = os.path.join(current_dir, "data", "trace.json")
    filter_name = request.args.get("name", None)

    if not os.path.exists(trace_path):
        return jsonify({"categories": []})

    with open(trace_path, "r") as f:
        traces = json.load(f)

    categories = {}

    for trace in traces:
        details = trace.get("details", {})
        tags = details.get("context_tags", [])

        for tag in tags:
            if filter_name and tag.lower() != filter_name.lower():
                continue

            if tag not in categories:
                categories[tag] = {
                    "name": tag,
                    "events": [],
                    "action_items": [],
                    "entities": {"people": set(), "projects": set(), "technologies": set()},
                    "summaries": [],
                    "timeline": [],
                }

            cat = categories[tag]
            cat["events"].append(details)
            cat["summaries"].append(details.get("content_summary", ""))
            cat["action_items"].extend(details.get("action_items", []))

            # Aggregate entities
            entities = details.get("entities", {})
            for person in entities.get("people", []):
                cat["entities"]["people"].add(person)
            for project in entities.get("projects", []):
                cat["entities"]["projects"].add(project)
            for tech in entities.get("technologies", []):
                cat["entities"]["technologies"].add(tech)

            # Timeline entry
            cat["timeline"].append({
                "timestamp": trace.get("timestamp", ""),
                "event_type": details.get("event_type", ""),
                "primary_entity": details.get("primary_entity", ""),
                "summary": details.get("content_summary", ""),
                "sentiment": details.get("sentiment", "neutral"),
                "action_items": details.get("action_items", []),
            })

    # Convert sets to lists for JSON serialization
    result = []
    for name, data in categories.items():
        result.append({
            "name": name,
            "event_count": len(data["events"]),
            "executive_summary": {
                "key_active_items": list(dict.fromkeys(data["action_items"]))[:5],
                "recent_changes": data["summaries"][:3],
                "people_involved": list(data["entities"]["people"]),
                "projects": list(data["entities"]["projects"]),
                "technologies": list(data["entities"]["technologies"]),
            },
            "timeline": data["timeline"],
        })

    return jsonify({"categories": result})


# ============================================================
# TRACE ENDPOINTS
# ============================================================

@app.route("/api/trace", methods=["GET"])
def get_trace():
    """Returns all trace events."""
    trace_path = os.path.join(current_dir, "data", "trace.json")

    if not os.path.exists(trace_path):
        return jsonify({"traces": []})

    with open(trace_path, "r") as f:
        traces = json.load(f)

    return jsonify({"traces": traces})


# ============================================================
# DASHBOARD ENDPOINTS
# ============================================================

@app.route("/api/dashboard", methods=["GET"])
def get_dashboard():
    """
    Returns dashboard data: tasks, calendar items, commitments.
    Extracted from trace events' action_items and entities.
    """
    trace_path = os.path.join(current_dir, "data", "trace.json")

    if not os.path.exists(trace_path):
        return jsonify({"cards": [], "stats": {}})

    with open(trace_path, "r") as f:
        traces = json.load(f)

    cards = []
    stats = {"total_events": len(traces), "total_tasks": 0, "total_people": set(), "categories": set()}

    for i, trace in enumerate(traces):
        details = trace.get("details", {})
        event_type = details.get("event_type", "")
        primary_entity = details.get("primary_entity", "")
        summary = details.get("content_summary", "")
        action_items = details.get("action_items", [])
        entities = details.get("entities", {})
        sentiment = details.get("sentiment", "neutral")
        tags = details.get("context_tags", [])
        timestamp = trace.get("timestamp", "")

        for tag in tags:
            stats["categories"].add(tag)
        for person in entities.get("people", []):
            stats["total_people"].add(person)

        # Create a card for the event itself (if it has a primary entity)
        if primary_entity:
            priority = "high" if sentiment == "negative" else "medium" if sentiment == "neutral" else "low"
            cards.append({
                "id": f"event_{i}",
                "title": primary_entity,
                "description": summary,
                "type": _map_event_to_card_type(event_type),
                "priority": priority,
                "status": "active",
                "timestamp": _format_timestamp(timestamp),
                "tags": tags,
                "source_event_type": event_type,
            })

        # Create task cards from action items
        for j, action in enumerate(action_items):
            stats["total_tasks"] += 1
            cards.append({
                "id": f"task_{i}_{j}",
                "title": action,
                "description": f"From: {primary_entity}",
                "type": "task",
                "priority": "high" if sentiment == "negative" else "medium",
                "status": "pending",
                "timestamp": _format_timestamp(timestamp),
                "tags": tags,
                "source_event_type": event_type,
            })

    # Convert sets for JSON
    stats["total_people"] = len(stats["total_people"])
    stats["categories"] = list(stats["categories"])

    return jsonify({"cards": cards, "stats": stats})


def _map_event_to_card_type(event_type):
    """Map backend event types to frontend card types."""
    mapping = {
        "CALENDAR": "calendar",
        "Email": "notification",
        "Meeting": "calendar",
        "SCREENSHOT": "notification",
        "AUDIO": "notification",
    }
    return mapping.get(event_type, "commitment")


def _format_timestamp(ts_str):
    """Format ISO timestamp to human-readable."""
    try:
        dt = datetime.fromisoformat(ts_str)
        return dt.strftime("%b %d, %I:%M %p")
    except:
        return ts_str


# ============================================================
# CHAT ENDPOINTS
# ============================================================

@app.route("/api/chat", methods=["POST"])
def chat():
    """
    Send a message to the ReflectAgent and get an AI response.
    Body: { "message": "...", "history": [...] }
    """
    data = request.get_json()
    user_message = data.get("message", "")

    if not user_message:
        return jsonify({"error": "No message provided"}), 400

    try:
        from memora_os.pipeline.reflect.agent import ReflectAgent
        agent = ReflectAgent()
        response = agent.query(user_message)

        return jsonify({
            "role": "assistant",
            "content": response,
            "timestamp": datetime.now().isoformat(),
        })
    except Exception as e:
        print(f"[API] Chat error: {e}")
        return jsonify({
            "role": "assistant",
            "content": f"Error processing your request: {str(e)}",
            "timestamp": datetime.now().isoformat(),
        }), 500


@app.route("/api/chat/history", methods=["GET"])
def get_chat_history():
    """Get saved chat sessions."""
    if not os.path.exists(CHAT_HISTORY_PATH):
        return jsonify({"sessions": []})

    with open(CHAT_HISTORY_PATH, "r") as f:
        sessions = json.load(f)

    return jsonify({"sessions": sessions})


@app.route("/api/chat/history", methods=["POST"])
def save_chat_history():
    """Save a chat session."""
    data = request.get_json()

    sessions = []
    if os.path.exists(CHAT_HISTORY_PATH):
        with open(CHAT_HISTORY_PATH, "r") as f:
            sessions = json.load(f)

    sessions.append(data)

    # Keep last 100 sessions
    if len(sessions) > 100:
        sessions = sessions[-100:]

    with open(CHAT_HISTORY_PATH, "w") as f:
        json.dump(sessions, f, indent=2)

    return jsonify({"success": True})


# ============================================================
# HEALTH CHECK
# ============================================================

@app.route("/api/health", methods=["GET"])
def health():
    """Health check endpoint."""
    trace_path = os.path.join(current_dir, "data", "trace.json")
    graph_path = os.path.join(current_dir, "data", "graph.json")

    return jsonify({
        "status": "ok",
        "timestamp": datetime.now().isoformat(),
        "trace_exists": os.path.exists(trace_path),
        "graph_exists": os.path.exists(graph_path),
        "graph_nodes": graph_storage.graph.number_of_nodes(),
        "graph_edges": graph_storage.graph.number_of_edges(),
    })


if __name__ == "__main__":
    print("=" * 60)
    print("🧠 MemoraOS API Server")
    print("   Bridging backend to frontend")
    print("=" * 60)
    print(f"Graph nodes: {graph_storage.graph.number_of_nodes()}")
    print(f"Graph edges: {graph_storage.graph.number_of_edges()}")
    print("-" * 60)
    app.run(host="0.0.0.0", port=5000, debug=True)
