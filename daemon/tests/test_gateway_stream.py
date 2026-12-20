from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.gateway.stream import (  # noqa: E402
    SSEBuffer,
    create_stream_converter,
)


def parse_frames(text):
    buffer = SSEBuffer()
    return buffer.feed(text) + buffer.flush()


def json_frames(text):
    frames = []
    for name, data in parse_frames(text):
        if data.strip() == "[DONE]":
            frames.append((name, "[DONE]"))
            continue
        frames.append((name, json.loads(data)))
    return frames


def sse(payload, event=None):
    prefix = f"event: {event}\n" if event else ""
    return f"{prefix}data: {json.dumps(payload, separators=(',', ':'))}\n\n"


def test_sse_buffer_handles_partial_multiline_and_comments():
    buffer = SSEBuffer()
    assert buffer.feed("event: message_start\ndata: {\"a\":") == []
    assert buffer.feed("1}\n\n") == [("message_start", '{"a":1}')]
    assert buffer.feed(": keep-alive\ndata: line1\ndata: line2\r\n\r\n") == [
        ("message", "line1\nline2")
    ]
    tail = SSEBuffer()
    assert tail.feed("data: tail") == []
    assert tail.flush() == [("message", "tail")]
    assert tail.flush() == []


def test_anthropic_stream_parser_emits_canonical_events():
    input_stream = (
        sse(
            {
                "type": "message_start",
                "message": {
                    "id": "msg_1",
                    "model": "claude-up",
                    "usage": {
                        "input_tokens": 10,
                        "cache_read_input_tokens": 3,
                        "output_tokens": 0,
                    },
                },
            },
            "message_start",
        )
        + sse(
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            },
            "content_block_start",
        )
        + sse(
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "Hello"},
            },
            "content_block_delta",
        )
        + sse(
            {"type": "content_block_stop", "index": 0},
            "content_block_stop",
        )
        + sse(
            {
                "type": "content_block_start",
                "index": 1,
                "content_block": {
                    "type": "tool_use",
                    "id": "tu_1",
                    "name": "lookup",
                    "input": {},
                },
            },
            "content_block_start",
        )
        + sse(
            {
                "type": "content_block_delta",
                "index": 1,
                "delta": {
                    "type": "input_json_delta",
                    "partial_json": '{"q":',
                },
            },
            "content_block_delta",
        )
        + sse(
            {
                "type": "content_block_delta",
                "index": 1,
                "delta": {
                    "type": "input_json_delta",
                    "partial_json": '"x"}',
                },
            },
            "content_block_delta",
        )
        + sse(
            {"type": "content_block_stop", "index": 1},
            "content_block_stop",
        )
        + sse(
            {
                "type": "message_delta",
                "delta": {"stop_reason": "tool_use", "stop_sequence": None},
                "usage": {"output_tokens": 5},
            },
            "message_delta",
        )
        + sse({"type": "message_stop"}, "message_stop")
    )
    converter = create_stream_converter("anthropic_messages", "anthropic_messages")
    events = converter.parser.feed(input_stream)
    events.extend(converter.parser.finish())
    assert [event["type"] for event in events] == [
        "start",
        "usage",
        "text_delta",
        "tool_use_start",
        "tool_use_delta",
        "tool_use_delta",
        "tool_use_stop",
        "usage",
        "stop",
        "done",
    ]
    assert events[0]["id"] == "msg_1"
    assert events[0]["model"] == "claude-up"
    assert events[1]["usage"]["input_tokens"] == 10
    assert events[1]["usage"]["cache_read_input_tokens"] == 3
    assert events[2]["text"] == "Hello"
    assert events[3] == {"type": "tool_use_start", "id": "tu_1", "name": "lookup"}
    assert events[4]["arguments_delta"] == '{"q":'
    assert events[5]["arguments_delta"] == '"x"}'
    assert events[7]["usage"]["output_tokens"] == 5
    assert events[8]["stop_reason"] == "tool_use"


def test_anthropic_stream_converts_to_openai_chat_sse():
    input_stream = (
        sse(
            {
                "type": "message_start",
                "message": {
                    "id": "msg_1",
                    "model": "claude-up",
                    "usage": {
                        "input_tokens": 10,
                        "cache_read_input_tokens": 3,
                        "output_tokens": 0,
                    },
                },
            },
            "message_start",
        )
        + sse(
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "Hello"},
            },
            "content_block_delta",
        )
        + sse(
            {
                "type": "content_block_start",
                "index": 1,
                "content_block": {
                    "type": "tool_use",
                    "id": "tu_1",
                    "name": "lookup",
                    "input": {},
                },
            },
            "content_block_start",
        )
        + sse(
            {
                "type": "content_block_delta",
                "index": 1,
                "delta": {"type": "input_json_delta", "partial_json": '{"q":'},
            },
            "content_block_delta",
        )
        + sse(
            {
                "type": "content_block_delta",
                "index": 1,
                "delta": {"type": "input_json_delta", "partial_json": '"x"}'},
            },
            "content_block_delta",
        )
        + sse(
            {"type": "content_block_stop", "index": 1},
            "content_block_stop",
        )
        + sse(
            {
                "type": "message_delta",
                "delta": {"stop_reason": "tool_use", "stop_sequence": None},
                "usage": {"output_tokens": 5},
            },
            "message_delta",
        )
        + sse({"type": "message_stop"}, "message_stop")
    )
    converter = create_stream_converter(
        "openai_chat", "anthropic_messages", client_model="gpt-5"
    )
    output = converter.feed(input_stream) + converter.finish()
    frames = json_frames(output)
    assert frames[-1] == ("message", "[DONE]")
    chunks = [payload for _, payload in frames[:-1]]
    assert chunks[0]["id"] == "msg_1"
    assert chunks[0]["model"] == "gpt-5"
    assert chunks[0]["object"] == "chat.completion.chunk"
    assert chunks[0]["choices"][0]["delta"] == {
        "role": "assistant",
        "content": "",
    }
    deltas = [chunk["choices"][0]["delta"] for chunk in chunks]
    assert {"content": "Hello"} in deltas
    tool_start = [
        delta["tool_calls"][0]
        for delta in deltas
        if delta.get("tool_calls")
        and "id" in delta["tool_calls"][0]
    ]
    assert tool_start[0]["id"] == "tu_1"
    assert tool_start[0]["function"]["name"] == "lookup"
    arg_parts = [
        delta["tool_calls"][0]["function"]["arguments"]
        for delta in deltas
        if delta.get("tool_calls")
        and "function" in delta["tool_calls"][0]
        and "arguments" in delta["tool_calls"][0]["function"]
        and "name" not in delta["tool_calls"][0]["function"]
    ]
    assert "".join(arg_parts) == '{"q":"x"}'
    final = chunks[-1]
    assert final["choices"][0]["finish_reason"] == "tool_calls"
    assert final["usage"] == {
        "prompt_tokens": 13,
        "completion_tokens": 5,
        "total_tokens": 18,
        "prompt_tokens_details": {"cached_tokens": 3},
    }


def test_openai_chat_stream_converts_to_anthropic_sse():
    input_stream = (
        sse(
            {
                "id": "chatcmpl_9",
                "object": "chat.completion.chunk",
                "created": 100,
                "model": "gpt-5",
                "choices": [
                    {
                        "index": 0,
                        "delta": {"role": "assistant", "content": ""},
                        "finish_reason": None,
                    }
                ],
            }
        )
        + sse(
            {
                "id": "chatcmpl_9",
                "object": "chat.completion.chunk",
                "created": 100,
                "model": "gpt-5",
                "choices": [
                    {
                        "index": 0,
                        "delta": {"reasoning_content": "plan"},
                        "finish_reason": None,
                    }
                ],
            }
        )
        + sse(
            {
                "id": "chatcmpl_9",
                "object": "chat.completion.chunk",
                "created": 100,
                "model": "gpt-5",
                "choices": [
                    {
                        "index": 0,
                        "delta": {"content": "Hi"},
                        "finish_reason": None,
                    }
                ],
            }
        )
        + sse(
            {
                "id": "chatcmpl_9",
                "object": "chat.completion.chunk",
                "created": 100,
                "model": "gpt-5",
                "choices": [
                    {
                        "index": 0,
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {"name": "lookup", "arguments": ""},
                                }
                            ]
                        },
                        "finish_reason": None,
                    }
                ],
            }
        )
        + sse(
            {
                "id": "chatcmpl_9",
                "object": "chat.completion.chunk",
                "created": 100,
                "model": "gpt-5",
                "choices": [
                    {
                        "index": 0,
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "function": {"arguments": '{"q":"x"}'},
                                }
                            ]
                        },
                        "finish_reason": None,
                    }
                ],
            }
        )
        + sse(
            {
                "id": "chatcmpl_9",
                "object": "chat.completion.chunk",
                "created": 100,
                "model": "gpt-5",
                "choices": [
                    {
                        "index": 0,
                        "delta": {},
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {
                    "prompt_tokens": 30,
                    "completion_tokens": 7,
                    "total_tokens": 37,
                    "prompt_tokens_details": {"cached_tokens": 5},
                },
            }
        )
        + "data: [DONE]\n\n"
    )
    converter = create_stream_converter(
        "anthropic_messages", "openai_chat", client_model="claude-sonnet"
    )
    output = converter.feed(input_stream) + converter.finish()
    frames = json_frames(output)
    names = [name for name, _ in frames]
    assert names[0] == "message_start"
    assert names[-2] == "message_delta"
    assert names[-1] == "message_stop"
    message_start = frames[0][1]["message"]
    assert message_start["id"] == "chatcmpl_9"
    assert message_start["model"] == "claude-sonnet"
    thinking_delta = [
        payload
        for name, payload in frames
        if name == "content_block_delta"
        and payload["delta"]["type"] == "thinking_delta"
    ]
    assert thinking_delta[0]["delta"]["thinking"] == "plan"
    text_delta = [
        payload
        for name, payload in frames
        if name == "content_block_delta"
        and payload["delta"]["type"] == "text_delta"
    ]
    assert text_delta[0]["delta"]["text"] == "Hi"
    tool_starts = [
        payload["content_block"]
        for name, payload in frames
        if name == "content_block_start"
        and payload["content_block"]["type"] == "tool_use"
    ]
    assert tool_starts[0]["id"] == "call_1"
    assert tool_starts[0]["name"] == "lookup"
    input_delta = [
        payload
        for name, payload in frames
        if name == "content_block_delta"
        and payload["delta"]["type"] == "input_json_delta"
    ]
    assert input_delta[0]["delta"]["partial_json"] == '{"q":"x"}'
    message_delta = frames[-2][1]
    assert message_delta["delta"]["stop_reason"] == "tool_use"
    assert message_delta["usage"] == {
        "input_tokens": 25,
        "output_tokens": 7,
        "cache_read_input_tokens": 5,
    }


def test_responses_stream_converts_to_gemini_sse():
    input_stream = (
        sse(
            {
                "type": "response.created",
                "response": {
                    "id": "resp_1",
                    "model": "gpt-5-up",
                    "status": "in_progress",
                    "output": [],
                },
            },
            "response.created",
        )
        + sse(
            {
                "type": "response.output_item.added",
                "output_index": 0,
                "item": {
                    "type": "message",
                    "id": "msg_1",
                    "role": "assistant",
                    "status": "in_progress",
                    "content": [{"type": "output_text", "text": "", "annotations": []}],
                },
            },
            "response.output_item.added",
        )
        + sse(
            {
                "type": "response.output_text.delta",
                "item_id": "msg_1",
                "output_index": 0,
                "content_index": 0,
                "delta": "Hello",
            },
            "response.output_text.delta",
        )
        + sse(
            {
                "type": "response.output_item.added",
                "output_index": 1,
                "item": {
                    "type": "function_call",
                    "id": "fc_1",
                    "call_id": "call_5",
                    "name": "lookup",
                    "arguments": "",
                    "status": "in_progress",
                },
            },
            "response.output_item.added",
        )
        + sse(
            {
                "type": "response.function_call_arguments.delta",
                "item_id": "fc_1",
                "output_index": 1,
                "delta": '{"q":"x"}',
            },
            "response.function_call_arguments.delta",
        )
        + sse(
            {
                "type": "response.output_item.done",
                "output_index": 1,
                "item": {
                    "type": "function_call",
                    "id": "fc_1",
                    "call_id": "call_5",
                    "name": "lookup",
                    "arguments": '{"q":"x"}',
                    "status": "completed",
                },
            },
            "response.output_item.done",
        )
        + sse(
            {
                "type": "response.completed",
                "response": {
                    "id": "resp_1",
                    "model": "gpt-5-up",
                    "status": "completed",
                    "output": [
                        {
                            "type": "message",
                            "id": "msg_1",
                            "role": "assistant",
                            "content": [{"type": "output_text", "text": "Hello"}],
                        },
                        {
                            "type": "function_call",
                            "id": "fc_1",
                            "call_id": "call_5",
                            "name": "lookup",
                            "arguments": '{"q":"x"}',
                        },
                    ],
                    "usage": {
                        "input_tokens": 20,
                        "output_tokens": 4,
                        "total_tokens": 24,
                        "input_tokens_details": {"cached_tokens": 4},
                    },
                },
            },
            "response.completed",
        )
    )
    converter = create_stream_converter(
        "gemini_native", "openai_responses", client_model="gemini-2.5-pro"
    )
    output = converter.feed(input_stream) + converter.finish()
    frames = json_frames(output)
    payloads = [payload for _, payload in frames]
    assert len(payloads) == 2
    first = payloads[0]
    assert first["modelVersion"] == "gemini-2.5-pro"
    assert first["responseId"] == "resp_1"
    assert first["candidates"][0]["content"]["parts"] == [{"text": "Hello"}]
    final = payloads[1]
    candidate = final["candidates"][0]
    assert candidate["finishReason"] == "STOP"
    assert candidate["content"]["parts"] == [
        {"functionCall": {"name": "lookup", "args": {"q": "x"}}}
    ]
    assert final["usageMetadata"] == {
        "promptTokenCount": 20,
        "candidatesTokenCount": 4,
        "totalTokenCount": 24,
        "cachedContentTokenCount": 4,
    }
    assert final["modelVersion"] == "gemini-2.5-pro"
    assert final["responseId"] == "resp_1"


def test_gemini_stream_converts_to_responses_sse():
    input_stream = (
        sse(
            {
                "candidates": [
                    {
                        "content": {"role": "model", "parts": [{"text": "Hi"}]},
                        "index": 0,
                    }
                ],
                "modelVersion": "gemini-2.5-pro-up",
                "responseId": "resp_g1",
            }
        )
        + sse(
            {
                "candidates": [
                    {
                        "content": {"role": "model", "parts": [{"text": " there"}]},
                        "finishReason": "STOP",
                        "index": 0,
                    }
                ],
                "usageMetadata": {
                    "promptTokenCount": 15,
                    "candidatesTokenCount": 3,
                    "totalTokenCount": 18,
                    "cachedContentTokenCount": 5,
                },
                "modelVersion": "gemini-2.5-pro-up",
                "responseId": "resp_g1",
            }
        )
    )
    converter = create_stream_converter(
        "openai_responses", "gemini_native", client_model="gpt-5"
    )
    output = converter.feed(input_stream) + converter.finish()
    frames = json_frames(output)
    events = [payload for _, payload in frames]
    types = [event["type"] for event in events]
    assert types[0] == "response.created"
    assert "response.output_item.added" in types
    assert types[-1] == "response.completed"
    deltas = [
        event["delta"]
        for event in events
        if event["type"] == "response.output_text.delta"
    ]
    assert deltas == ["Hi", " there"]
    completed = events[-1]["response"]
    assert completed["id"] == "resp_g1"
    assert completed["model"] == "gpt-5"
    assert completed["status"] == "completed"
    assert completed["output_text"] == "Hi there"
    assert completed["output"][0]["type"] == "message"
    assert completed["output"][0]["content"][0]["text"] == "Hi there"
    assert completed["usage"] == {
        "input_tokens": 15,
        "output_tokens": 3,
        "total_tokens": 18,
        "input_tokens_details": {"cached_tokens": 5},
    }


def test_parallel_openai_tool_calls_convert_to_anthropic_and_responses():
    chunks = [
        {
            "id": "chatcmpl_p",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": "gpt-5",
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "call_a",
                                "type": "function",
                                "function": {"name": "f", "arguments": ""},
                            }
                        ]
                    },
                    "finish_reason": None,
                }
            ],
        },
        {
            "id": "chatcmpl_p",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": "gpt-5",
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 1,
                                "id": "call_b",
                                "type": "function",
                                "function": {"name": "g", "arguments": ""},
                            }
                        ]
                    },
                    "finish_reason": None,
                }
            ],
        },
        {
            "id": "chatcmpl_p",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": "gpt-5",
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "function": {"arguments": '{"a":1}'},
                            }
                        ]
                    },
                    "finish_reason": None,
                }
            ],
        },
        {
            "id": "chatcmpl_p",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": "gpt-5",
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 1,
                                "function": {"arguments": '{"b":2}'},
                            }
                        ]
                    },
                    "finish_reason": None,
                }
            ],
        },
        {
            "id": "chatcmpl_p",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": "gpt-5",
            "choices": [
                {"index": 0, "delta": {}, "finish_reason": "tool_calls"}
            ],
        },
    ]
    input_stream = "".join(sse(chunk) for chunk in chunks) + "data: [DONE]\n\n"

    anthropic = create_stream_converter(
        "anthropic_messages", "openai_chat", client_model="claude-sonnet"
    )
    anthropic_output = anthropic.feed(input_stream) + anthropic.finish()
    anthropic_frames = json_frames(anthropic_output)
    tool_starts = [
        payload["content_block"]
        for name, payload in anthropic_frames
        if name == "content_block_start"
        and payload["content_block"]["type"] == "tool_use"
    ]
    assert [block["id"] for block in tool_starts] == ["call_a", "call_b"]
    assert [block["name"] for block in tool_starts] == ["f", "g"]
    partials = [
        payload["delta"]["partial_json"]
        for name, payload in anthropic_frames
        if name == "content_block_delta"
        and payload["delta"]["type"] == "input_json_delta"
    ]
    assert partials == ['{"a":1}', '{"b":2}']
    message_delta = [
        payload for name, payload in anthropic_frames if name == "message_delta"
    ][0]
    assert message_delta["delta"]["stop_reason"] == "tool_use"

    responses = create_stream_converter(
        "openai_responses", "openai_chat", client_model="gpt-5"
    )
    responses_output = responses.feed(input_stream) + responses.finish()
    response_frames = json_frames(responses_output)
    completed = [
        payload["response"]
        for _, payload in response_frames
        if payload.get("type") == "response.completed"
    ][0]
    calls = [
        item for item in completed["output"] if item["type"] == "function_call"
    ]
    assert [(item["call_id"], item["name"], item["arguments"]) for item in calls] == [
        ("call_a", "f", '{"a":1}'),
        ("call_b", "g", '{"b":2}'),
    ]


def test_responses_completed_only_fallback_and_error_mapping():
    completed_only = sse(
        {
            "type": "response.completed",
            "response": {
                "id": "resp_2",
                "model": "gpt-5-up",
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "id": "msg_1",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "Fallback"}],
                    },
                    {
                        "type": "function_call",
                        "id": "fc_1",
                        "call_id": "call_1",
                        "name": "lookup",
                        "arguments": '{"a":1}',
                    },
                ],
                "usage": {"input_tokens": 5, "output_tokens": 2},
            },
        },
        "response.completed",
    )
    converter = create_stream_converter(
        "anthropic_messages", "openai_responses", client_model="claude-sonnet"
    )
    frames = json_frames(converter.feed(completed_only) + converter.finish())
    text_deltas = [
        payload["delta"]["text"]
        for name, payload in frames
        if name == "content_block_delta"
        and payload["delta"]["type"] == "text_delta"
    ]
    assert text_deltas == ["Fallback"]
    tool_starts = [
        payload["content_block"]
        for name, payload in frames
        if name == "content_block_start"
        and payload["content_block"]["type"] == "tool_use"
    ]
    assert tool_starts[0]["id"] == "call_1"
    message_delta = [
        payload for name, payload in frames if name == "message_delta"
    ][0]
    assert message_delta["usage"] == {"input_tokens": 5, "output_tokens": 2}

    anthropic_error = (
        sse(
            {
                "type": "error",
                "error": {"type": "overloaded_error", "message": "busy"},
            },
            "error",
        )
    )
    openai_converter = create_stream_converter(
        "openai_chat", "anthropic_messages", client_model="gpt-5"
    )
    openai_out = openai_converter.feed(anthropic_error) + openai_converter.finish()
    openai_frames = json_frames(openai_out)
    assert len(openai_frames) == 1
    assert openai_frames[0][1] == {
        "error": {
            "message": "busy",
            "type": "server_error",
            "code": "overloaded_error",
        }
    }

    gemini_context_error = sse(
        {
            "error": {
                "code": 400,
                "message": "maximum context length exceeded",
                "status": "INVALID_ARGUMENT",
            }
        }
    )
    responses_converter = create_stream_converter(
        "openai_responses", "gemini_native", client_model="gpt-5"
    )
    responses_out = (
        responses_converter.feed(gemini_context_error) + responses_converter.finish()
    )
    responses_frames = json_frames(responses_out)
    assert responses_frames[0][0] == "error"
    assert responses_frames[0][1]["code"] == "context_length_exceeded"
    assert responses_frames[0][1]["message"] == "maximum context length exceeded"


def test_converter_handles_arbitrary_chunk_boundaries():
    input_stream = (
        sse(
            {
                "type": "message_start",
                "message": {
                    "id": "msg_split",
                    "model": "claude-up",
                    "usage": {"input_tokens": 4, "output_tokens": 0},
                },
            },
            "message_start",
        )
        + sse(
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "chunked"},
            },
            "content_block_delta",
        )
        + sse(
            {
                "type": "message_delta",
                "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                "usage": {"output_tokens": 2},
            },
            "message_delta",
        )
        + sse({"type": "message_stop"}, "message_stop")
    )
    whole = create_stream_converter(
        "openai_chat", "anthropic_messages", client_model="gpt-5"
    )
    whole_output = whole.feed(input_stream) + whole.finish()

    piecewise = create_stream_converter(
        "openai_chat", "anthropic_messages", client_model="gpt-5"
    )
    parts = []
    for index in range(0, len(input_stream), 7):
        parts.append(piecewise.feed(input_stream[index : index + 7]))
    parts.append(piecewise.finish())
    piecewise_output = "".join(parts)
    assert json_frames(piecewise_output) == json_frames(whole_output)
    frames = json_frames(piecewise_output)
    assert frames[-1] == ("message", "[DONE]")
    contents = [
        payload["choices"][0]["delta"].get("content")
        for _, payload in frames[:-1]
        if isinstance(payload, dict)
    ]
    assert "chunked" in contents
    final = frames[-2][1]
    assert final["choices"][0]["finish_reason"] == "stop"
    assert final["usage"] == {
        "prompt_tokens": 4,
        "completion_tokens": 2,
        "total_tokens": 6,
    }
