import fnmatch
import json
import os
import random
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

MODES = {"ok", "error", "timeout", "malformed"}
MALFORMED_KINDS = {"invalid_json", "empty_body", "wrong_schema", "bad_sse"}
DEFAULT_STATUS = {"ok": 200, "error": 500, "timeout": 504, "malformed": 200}
CREATED = 1700000000


def env_str(name, default=None):
    value = os.environ.get(name)
    return value if value else default


def env_int(name, default):
    value = env_str(name)
    return int(value) if value is not None else default


def env_float(name, default):
    value = env_str(name)
    return float(value) if value is not None else default


def env_bool(name, default=False):
    value = env_str(name)
    if value is None:
        return default
    return value.lower() in {"1", "true", "yes", "on"}


def action_from_env(prefix, mode):
    action = {"mode": env_str(f"{prefix}_MODE", mode)}
    for key, cast in (
        ("STATUS", int),
        ("LATENCY_MS", int),
        ("BODY", str),
        ("MALFORMED_KIND", str),
    ):
        value = env_str(f"{prefix}_{key}")
        if value is not None:
            action[key.lower()] = cast(value)
    return action


def normalize_action(action):
    mode = action.get("mode", "ok")
    if mode not in MODES:
        raise ValueError(f"invalid mode: {mode}")
    kind = action.get("malformed_kind", "invalid_json")
    if kind not in MALFORMED_KINDS:
        raise ValueError(f"invalid malformed_kind: {kind}")
    return {
        "mode": mode,
        "status": int(action.get("status", DEFAULT_STATUS[mode])),
        "latency_ms": max(0, int(action.get("latency_ms", 120000 if mode == "timeout" else 0))),
        "body": action.get("body"),
        "malformed_kind": kind,
    }


def load_config():
    config = {
        "default": action_from_env("FAKE_LLM", "ok"),
        "health": {"mode": env_str("FAKE_LLM_HEALTH_MODE", "ok")},
        "intermittent": {
            "enabled": env_bool("FAKE_LLM_INTERMITTENT_ENABLED", False),
            "every_n": env_int("FAKE_LLM_EVERY_N", 0),
            "percent": env_float("FAKE_LLM_FAIL_PERCENT", 0),
            "seed": env_int("FAKE_LLM_SEED", 42),
            "warmup_ok": env_int("FAKE_LLM_WARMUP_OK", 0),
            "fail": action_from_env("FAKE_LLM_FAIL", "error"),
        },
        "rules": [],
    }
    path = env_str("FAKE_LLM_CONFIG")
    if path:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        for key in ("default", "health"):
            if isinstance(data.get(key), dict):
                config[key].update(data[key])
        if isinstance(data.get("intermittent"), dict):
            inter = data["intermittent"]
            for key in ("enabled", "every_n", "percent", "seed", "warmup_ok"):
                if key in inter:
                    config["intermittent"][key] = inter[key]
            if isinstance(inter.get("fail"), dict):
                config["intermittent"]["fail"].update(inter["fail"])
        if isinstance(data.get("rules"), list):
            config["rules"] = data["rules"]
    inter = config["intermittent"]
    if not inter["enabled"]:
        inter["enabled"] = inter["every_n"] > 0 or inter["percent"] > 0
    normalize_action(config["default"])
    normalize_action(config["health"])
    normalize_action(inter["fail"])
    return config


def match_rule(rules, method, path, model, stream):
    for rule in rules:
        match = rule.get("match", {})
        if not fnmatch.fnmatchcase(method.upper(), str(match.get("method", "*")).upper()):
            continue
        if not fnmatch.fnmatchcase(path, str(match.get("path", "*"))):
            continue
        if "model" in match and not fnmatch.fnmatchcase(model or "", str(match["model"])):
            continue
        if "stream" in match and bool(stream) != bool(match["stream"]):
            continue
        return rule.get("action", {})
    return None


def intermittent_fails(inter, count):
    if not inter["enabled"] or count <= inter["warmup_ok"]:
        return False
    if inter["every_n"] > 0 and count % inter["every_n"] == 0:
        return True
    if inter["percent"] > 0:
        return random.Random(f"{inter['seed']}:{count}").randrange(100) < inter["percent"]
    return False


def detect_route(path, body):
    clean = path.rstrip("/") or "/"
    if clean in ("/health", "/healthz"):
        return "health", None, False
    if clean in ("/v1/models", "/models"):
        return "models", None, False
    if clean in ("/v1/chat/completions", "/chat/completions"):
        return "chat", body.get("model"), bool(body.get("stream"))
    if clean in ("/v1/embeddings", "/embeddings"):
        return "embeddings", body.get("model"), False
    if clean in ("/v1/messages", "/messages"):
        return "messages", body.get("model"), bool(body.get("stream"))
    gemini = re.match(r"^/(?:v1beta/)?models/([^/:]+):(streamGenerateContent|generateContent)$", clean)
    if gemini:
        streaming = gemini.group(2) == "streamGenerateContent"
        return ("gemini_stream" if streaming else "gemini"), gemini.group(1), streaming
    return "unknown", None, False


def build_success(kind, model, stream, count):
    model = model or "fake-model"
    if kind == "health":
        return 200, "application/json", json.dumps({"status": "ok"}).encode()
    if kind == "models":
        return 200, "application/json", json.dumps({
            "object": "list",
            "data": [
                {"id": name, "object": "model", "created": CREATED, "owned_by": "fake-llm"}
                for name in ("fake-model", "chat", "coding")
            ],
        }).encode()
    if kind == "chat":
        completion_id = f"chatcmpl-fake-{count}"
        if stream:
            chunks = [
                {
                    "id": completion_id,
                    "object": "chat.completion.chunk",
                    "created": CREATED,
                    "model": model,
                    "choices": [{"index": 0, "delta": {"role": "assistant", "content": "fake llm response"}, "finish_reason": None}],
                },
                {
                    "id": completion_id,
                    "object": "chat.completion.chunk",
                    "created": CREATED,
                    "model": model,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                },
            ]
            data = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"
            return 200, "text/event-stream", data.encode()
        return 200, "application/json", json.dumps({
            "id": completion_id,
            "object": "chat.completion",
            "created": CREATED,
            "model": model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "fake llm response"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }).encode()
    if kind == "embeddings":
        return 200, "application/json", json.dumps({
            "object": "list",
            "data": [{"object": "embedding", "index": 0, "embedding": [0.0, 0.1, 0.2, 0.3]}],
            "model": model,
            "usage": {"prompt_tokens": 1, "total_tokens": 1},
        }).encode()
    if kind == "messages":
        message = {
            "id": f"msg-fake-{count}",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": [{"type": "text", "text": "fake llm response"}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
        if stream:
            events = [
                ("message_start", {"type": "message_start", "message": message}),
                ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
                ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "fake llm response"}}),
                ("content_block_stop", {"type": "content_block_stop", "index": 0}),
                ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 1}}),
                ("message_stop", {"type": "message_stop"}),
            ]
            data = "".join(f"event: {event}\ndata: {json.dumps(payload)}\n\n" for event, payload in events)
            return 200, "text/event-stream", data.encode()
        return 200, "application/json", json.dumps(message).encode()
    if kind in ("gemini", "gemini_stream"):
        payload = {
            "candidates": [{
                "content": {"parts": [{"text": "fake llm response"}], "role": "model"},
                "finishReason": "STOP",
                "index": 0,
            }],
            "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1, "totalTokenCount": 2},
            "modelVersion": model,
        }
        if kind == "gemini_stream":
            return 200, "text/event-stream", f"data: {json.dumps(payload)}\n\n".encode()
        return 200, "application/json", json.dumps(payload).encode()
    return 404, "application/json", json.dumps({
        "error": {"message": "unknown endpoint", "type": "not_found", "code": 404}
    }).encode()


def build_failure(action, count):
    body = action["body"]
    if action["mode"] == "malformed" and body is None:
        kind = action["malformed_kind"]
        if kind == "empty_body":
            return action["status"], "application/json", b""
        if kind == "wrong_schema":
            return action["status"], "application/json", json.dumps({"unexpected": True, "count": count}).encode()
        if kind == "bad_sse":
            return action["status"], "text/event-stream", b"data: {broken json\n\ndata: [DONE]\n\n"
        return action["status"], "application/json", b'{"error": "truncated'
    if body is None:
        body = {
            "error": {
                "message": f"fake-llm {action['mode']} (status {action['status']})",
                "type": "fake_llm_error",
                "code": action["status"],
            }
        }
    if isinstance(body, str):
        try:
            json.loads(body)
            content_type = "application/json"
        except ValueError:
            content_type = "text/event-stream" if action["malformed_kind"] == "bad_sse" else "text/plain"
        payload = body.encode()
    else:
        content_type = "application/json"
        payload = json.dumps(body).encode()
    return action["status"], content_type, payload


class FakeLLMHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        pass

    def do_GET(self):
        self.handle_request("GET")

    def do_POST(self):
        self.handle_request("POST")

    def do_PUT(self):
        self.handle_request("PUT")

    def do_DELETE(self):
        self.handle_request("DELETE")

    def read_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length > 0 else b""
        if not raw:
            return {}
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except ValueError:
            return {}

    def handle_request(self, method):
        parsed = urlsplit(self.path)
        path = parsed.path
        body = self.read_body()
        kind, model, stream = detect_route(path, body)
        config = self.server.fake_config
        if kind == "health":
            count = 0
            action = normalize_action(config["health"])
        else:
            with self.server.counter_lock:
                self.server.request_count += 1
                count = self.server.request_count
            rule_action = match_rule(config["rules"], method, path, model, stream)
            if rule_action is not None:
                action = normalize_action({**config["default"], **rule_action})
            elif intermittent_fails(config["intermittent"], count):
                action = normalize_action({**config["default"], **config["intermittent"]["fail"]})
            else:
                action = normalize_action(config["default"])
        if action["latency_ms"]:
            time.sleep(action["latency_ms"] / 1000)
        if action["mode"] == "ok" and action["body"] is None:
            status, content_type, payload = build_success(kind, model, stream, count)
        else:
            status, content_type, payload = build_failure(action, count)
        print(f"{method} {path} model={model or '-'} stream={stream} -> {status} ({action['mode']})", flush=True)
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError):
                pass


def main():
    config = load_config()
    host = env_str("FAKE_LLM_HOST", "0.0.0.0")
    port = env_int("FAKE_LLM_PORT", 8080)
    server = ThreadingHTTPServer((host, port), FakeLLMHandler)
    server.daemon_threads = True
    server.fake_config = config
    server.counter_lock = threading.Lock()
    server.request_count = 0
    print(f"fake-llm listening on {host}:{port} (config: {env_str('FAKE_LLM_CONFIG', 'env')})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
