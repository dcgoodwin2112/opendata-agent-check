"""A loopback model provider: both wire formats, from a script. It records what it was sent."""

import json
import time

from .support import Portal

ANTHROPIC_PATH = "/v1/messages"
OPENAI_PATH = "/v1/chat/completions"


def anthropic_reply(text="", calls=(), stop="end_turn", usage=(11, 7)):
    content = ([{"type": "text", "text": text}] if text else []) + [
        {"type": "tool_use", "id": call_id, "name": name, "input": arguments} for call_id, name, arguments in calls]
    document = {"id": "msg_1", "type": "message", "role": "assistant", "content": content, "stop_reason": stop}
    if usage is not None:
        document["usage"] = {"input_tokens": usage[0], "output_tokens": usage[1]}
    return document


def openai_reply(text=None, calls=(), stop="stop", usage=(11, 7)):
    message = {"role": "assistant", "content": text}
    if calls:
        message["tool_calls"] = [{"id": call_id, "type": "function", "function": {
            "name": name, "arguments": arguments if isinstance(arguments, str) else json.dumps(arguments)}}
            for call_id, name, arguments in calls]
    document = {"id": "c1", "object": "chat.completion", "choices": [{"index": 0, "message": message, "finish_reason": stop}]}
    if usage is not None:
        document["usage"] = {"prompt_tokens": usage[0], "completion_tokens": usage[1]}
    return document


class Provider:
    """`script` is a list of answers, taken in turn (the last repeats). An answer
    is a dict: status, body (bytes, or a document), headers (a list of pairs, so a
    header can be sent twice), delay (seconds before the status line), trickle
    (seconds between single bytes of the body), drop (close after reading the
    request), declared (a Content-Length other than the body's)."""

    def __init__(self, script=(), tls=True):
        self.script = list(script)
        self.requests = []  # (path, headers, body)
        self.portal = Portal(tls=tls, routes={ANTHROPIC_PATH: self._serve, OPENAI_PATH: self._serve})
        self.port = self.portal.port

    def close(self):
        self.portal.close()

    def _serve(self, handler):
        length = int(handler.headers.get("Content-Length", 0))
        body = handler.rfile.read(length)
        self.requests.append((handler.path, {k.lower(): v for k, v in handler.headers.items()}, body))
        answer = self.script[min(len(self.requests), len(self.script)) - 1] if self.script else {}
        if answer and not set(answer) & {"status", "body", "headers", "delay", "trickle", "drop", "declared", "unframed"}:
            answer = {"body": answer}  # a reply document on its own
        if answer.get("drop"):
            handler.close_connection = True
            handler.connection.close()
            return
        if answer.get("delay"):
            time.sleep(answer["delay"])
        payload = answer.get("body", anthropic_reply("ok"))
        if not isinstance(payload, bytes):
            payload = json.dumps(payload).encode()
        handler.send_response(answer.get("status", 200))
        headers = list(answer.get("headers", [("Content-Type", "application/json")]))
        for name, value in headers:
            handler.send_header(name, value)
        if not answer.get("unframed"):  # else the body ends when the connection does
            handler.send_header("Content-Length", str(answer.get("declared", len(payload))))
        handler.end_headers()
        try:
            if answer.get("trickle"):
                for byte in payload:
                    handler.wfile.write(bytes([byte]))
                    handler.wfile.flush()
                    time.sleep(answer["trickle"])
            else:
                handler.wfile.write(payload)
        except OSError:
            pass
