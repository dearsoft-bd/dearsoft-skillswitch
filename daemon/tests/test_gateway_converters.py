from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.gateway import convert  # noqa: E402
from dearsoft_skillsd.gateway.errors import error_payload  # noqa: E402


def test_anthropic_messages_parse_render_and_response():
    body = {
        "model": "claude-sonnet-4-5",
        "max_tokens": 128,
        "temperature": 0.2,
        "stop_sequences": ["END"],
        "stream": True,
        "system": [
            {"type": "text", "text": "sys", "cache_control": {"type": "ephemeral"}}
        ],
        "tools": [
            {
                "name": "get_weather",
                "description": "w",
                "input_schema": {
                    "type": "object",
                    "properties": {"city": {"type": "string"}},
                    "required": ["city"],
                },
            }
        ],
        "tool_choice": {"type": "auto"},
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "hi"},
                    {
                        "type": "image",
                        "source": {"type": "base64", "media_type": "image/png", "data": "QUJD"},
                    },
                ],
            },
            {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "think", "signature": "sig"},
                    {"type": "text", "text": "calling"},
                    {
                        "type": "tool_use",
                        "id": "tu_1",
                        "name": "get_weather",
                        "input": {"city": "Dhaka"},
                    },
                ],
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "tu_1",
                        "content": [{"type": "text", "text": "sunny"}],
                    }
                ],
            },
        ],
    }
    canonical = convert.parse_request("anthropic_messages", body)
    assert canonical["model"] == "claude-sonnet-4-5"
    assert canonical["max_tokens"] == 128
    assert canonical["temperature"] == 0.2
    assert canonical["stop"] == ["END"]
    assert canonical["stream"] is True
    assert canonical["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert canonical["tools"][0]["name"] == "get_weather"
    assert canonical["tool_choice"] == {"mode": "auto"}
    messages = canonical["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant", "user"]
    assert messages[0]["content"][1]["source"]["media_type"] == "image/png"
    assert messages[1]["content"][0] == {"type": "thinking", "text": "think", "signature": "sig"}
    assert messages[1]["content"][2]["type"] == "tool_use"
    assert messages[1]["content"][2]["input"] == {"city": "Dhaka"}
    assert messages[2]["content"][0]["type"] == "tool_result"
    assert messages[2]["content"][0]["tool_use_id"] == "tu_1"
    assert messages[2]["content"][0]["content"][0]["text"] == "sunny"

    rendered = convert.render_request(
        "anthropic_messages", canonical, upstream_model="claude-upstream"
    )
    assert rendered["model"] == "claude-upstream"
    assert rendered["max_tokens"] == 128
    assert rendered["stream"] is True
    assert rendered["stop_sequences"] == ["END"]
    assert rendered["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert rendered["tools"][0]["input_schema"]["required"] == ["city"]
    assert rendered["tool_choice"] == {"type": "auto"}
    out_messages = rendered["messages"]
    assert [m["role"] for m in out_messages] == ["user", "assistant", "user"]
    assert out_messages[1]["content"][0]["type"] == "thinking"
    assert out_messages[1]["content"][0]["signature"] == "sig"
    assert out_messages[2]["content"][0]["type"] == "tool_result"
    assert out_messages[2]["content"][0]["content"][0]["text"] == "sunny"

    response_body = {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-upstream",
        "content": [
            {"type": "thinking", "thinking": "hmm", "signature": "s"},
            {"type": "text", "text": "Hello"},
            {
                "type": "tool_use",
                "id": "tu_2",
                "name": "get_weather",
                "input": {"city": "Dhaka"},
            },
        ],
        "stop_reason": "tool_use",
        "stop_sequence": None,
        "usage": {
            "input_tokens": 10,
            "output_tokens": 5,
            "cache_read_input_tokens": 3,
            "cache_creation_input_tokens": 2,
        },
    }
    parsed = convert.parse_response(
        "anthropic_messages", response_body, requested_model="claude-sonnet-4-5"
    )
    assert parsed["id"] == "msg_1"
    assert parsed["stop_reason"] == "tool_use"
    assert parsed["usage"] == {
        "input_tokens": 10,
        "output_tokens": 5,
        "cache_read_input_tokens": 3,
        "cache_creation_input_tokens": 2,
    }
    assert [b["type"] for b in parsed["content"]] == ["thinking", "text", "tool_use"]
    rendered_response = convert.render_response(
        "anthropic_messages", parsed, client_model="claude-sonnet-4-5"
    )
    assert rendered_response["id"] == "msg_1"
    assert rendered_response["type"] == "message"
    assert rendered_response["model"] == "claude-sonnet-4-5"
    assert rendered_response["stop_reason"] == "tool_use"
    assert rendered_response["content"][1] == {"type": "text", "text": "Hello"}
    assert rendered_response["content"][2]["type"] == "tool_use"
    assert rendered_response["usage"]["input_tokens"] == 10
    assert rendered_response["usage"]["cache_read_input_tokens"] == 3


def test_openai_chat_parse_render_and_response():
    body = {
        "model": "gpt-5",
        "temperature": 0.5,
        "max_completion_tokens": 200,
        "messages": [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "hello"},
            {
                "role": "assistant",
                "content": None,
                "reasoning_content": "thinking",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "lookup", "arguments": '{"q":"x"}'},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_1", "content": "result text"},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "again"},
                    {
                        "type": "image_url",
                        "image_url": {"url": "data:image/png;base64,QUJD"},
                    },
                ],
            },
        ],
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "lookup",
                    "description": "d",
                    "parameters": {"type": "object", "properties": {"q": {"type": "string"}}},
                },
            }
        ],
        "tool_choice": "required",
        "stop": ["STOP"],
        "reasoning_effort": "high",
    }
    canonical = convert.parse_request("openai_chat", body)
    assert canonical["model"] == "gpt-5"
    assert canonical["system"][0]["text"] == "sys"
    assert canonical["tools"][0]["name"] == "lookup"
    assert canonical["tool_choice"] == {"mode": "required"}
    assert canonical["max_tokens"] == 200
    assert canonical["extra"]["use_max_completion_tokens"] is True
    assert canonical["temperature"] == 0.5
    assert canonical["stop"] == ["STOP"]
    assert canonical["extra"]["reasoning_effort"] == "high"
    assert [m["role"] for m in canonical["messages"]] == ["user", "assistant", "tool", "user"]
    assistant = canonical["messages"][1]["content"]
    assert [b["type"] for b in assistant] == ["thinking", "tool_use"]
    assert assistant[1]["id"] == "call_1"
    assert assistant[1]["input"] == {"q": "x"}
    tool_msg = canonical["messages"][2]["content"][0]
    assert tool_msg["type"] == "tool_result"
    assert tool_msg["tool_use_id"] == "call_1"
    assert tool_msg["content"][0]["text"] == "result text"
    last_user = canonical["messages"][3]["content"]
    assert last_user[1]["source"] == {
        "type": "base64",
        "media_type": "image/png",
        "data": "QUJD",
    }

    rendered = convert.render_request("openai_chat", canonical, upstream_model="gpt-5-up")
    assert rendered["model"] == "gpt-5-up"
    assert rendered["max_completion_tokens"] == 200
    assert "max_tokens" not in rendered
    messages = rendered["messages"]
    assert messages[0] == {"role": "system", "content": "sys"}
    assert messages[1] == {"role": "user", "content": "hello"}
    assert messages[2]["role"] == "assistant"
    assert messages[2]["content"] is None
    assert messages[2]["reasoning_content"] == "thinking"
    assert messages[2]["tool_calls"][0]["id"] == "call_1"
    assert messages[2]["tool_calls"][0]["function"]["name"] == "lookup"
    assert messages[2]["tool_calls"][0]["function"]["arguments"] == '{"q":"x"}'
    assert messages[3] == {"role": "tool", "tool_call_id": "call_1", "content": "result text"}
    assert messages[4]["role"] == "user"
    assert isinstance(messages[4]["content"], list)
    assert messages[4]["content"][0] == {"type": "text", "text": "again"}
    assert messages[4]["content"][1]["type"] == "image_url"
    assert rendered["tools"][0]["function"]["name"] == "lookup"
    assert rendered["tool_choice"] == "required"
    assert rendered["stop"] == ["STOP"]
    assert rendered["reasoning_effort"] == "high"

    response_body = {
        "id": "chatcmpl_1",
        "object": "chat.completion",
        "created": 123,
        "model": "gpt-5-up",
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": "Hi there",
                    "reasoning_content": "why",
                    "tool_calls": [
                        {
                            "id": "call_9",
                            "type": "function",
                            "function": {"name": "lookup", "arguments": '{"q":"y"}'},
                        }
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ],
        "usage": {
            "prompt_tokens": 100,
            "completion_tokens": 30,
            "total_tokens": 130,
            "prompt_tokens_details": {"cached_tokens": 20},
        },
    }
    parsed = convert.parse_response("openai_chat", response_body, requested_model="gpt-5")
    assert parsed["id"] == "chatcmpl_1"
    assert parsed["created_at"] == 123
    assert parsed["stop_reason"] == "tool_use"
    assert parsed["usage"] == {
        "input_tokens": 80,
        "output_tokens": 30,
        "cache_read_input_tokens": 20,
    }
    assert [b["type"] for b in parsed["content"]] == ["thinking", "text", "tool_use"]
    assert parsed["content"][2]["input"] == {"q": "y"}

    rendered_response = convert.render_response("openai_chat", parsed, client_model="gpt-5")
    assert rendered_response["id"] == "chatcmpl_1"
    assert rendered_response["model"] == "gpt-5"
    assert rendered_response["created"] == 123
    choice = rendered_response["choices"][0]
    assert choice["finish_reason"] == "tool_calls"
    assert choice["message"]["content"] == "Hi there"
    assert choice["message"]["reasoning_content"] == "why"
    assert choice["message"]["tool_calls"][0]["function"]["arguments"] == '{"q":"y"}'
    assert rendered_response["usage"]["prompt_tokens"] == 100
    assert rendered_response["usage"]["completion_tokens"] == 30
    assert rendered_response["usage"]["total_tokens"] == 130
    assert rendered_response["usage"]["prompt_tokens_details"] == {"cached_tokens": 20}


def test_openai_responses_parse_render_and_response():
    body = {
        "model": "gpt-5",
        "instructions": "follow rules",
        "input": [
            {
                "type": "message",
                "role": "user",
                "content": [
                    {"type": "input_text", "text": "hello"},
                    {"type": "input_image", "image_url": "https://img.test/a.png"},
                ],
            },
            {"type": "reasoning", "summary": [{"type": "summary_text", "text": "plan"}]},
            {
                "type": "function_call",
                "call_id": "call_1",
                "name": "lookup",
                "arguments": '{"q":"x"}',
            },
            {"type": "function_call_output", "call_id": "call_1", "output": "tool says hi"},
        ],
        "tools": [
            {
                "type": "function",
                "name": "lookup",
                "description": "d",
                "parameters": {"type": "object"},
            }
        ],
        "tool_choice": {"type": "function", "name": "lookup"},
        "max_output_tokens": 256,
        "reasoning": {"effort": "medium"},
        "stream": True,
    }
    canonical = convert.parse_request("openai_responses", body)
    assert canonical["model"] == "gpt-5"
    assert canonical["system"][0]["text"] == "follow rules"
    assert canonical["max_tokens"] == 256
    assert canonical["stream"] is True
    assert canonical["extra"]["reasoning_effort"] == "medium"
    assert canonical["tools"][0]["name"] == "lookup"
    assert canonical["tool_choice"] == {"mode": "tool", "name": "lookup"}
    assert [m["role"] for m in canonical["messages"]] == ["user", "assistant", "tool"]
    assistant = canonical["messages"][1]["content"]
    assert [b["type"] for b in assistant] == ["thinking", "tool_use"]
    assert assistant[1]["id"] == "call_1"
    assert assistant[1]["input"] == {"q": "x"}
    assert canonical["messages"][0]["content"][1]["source"] == {
        "type": "url",
        "url": "https://img.test/a.png",
    }
    assert canonical["messages"][2]["content"][0]["tool_use_id"] == "call_1"
    assert canonical["messages"][2]["content"][0]["content"][0]["text"] == "tool says hi"

    rendered = convert.render_request("openai_responses", canonical, upstream_model="gpt-5-up")
    assert rendered["model"] == "gpt-5-up"
    assert rendered["instructions"] == "follow rules"
    assert rendered["max_output_tokens"] == 256
    assert rendered["reasoning"] == {"effort": "medium"}
    assert rendered["stream"] is True
    assert rendered["tools"][0] == {
        "type": "function",
        "name": "lookup",
        "description": "d",
        "parameters": {"type": "object"},
    }
    assert rendered["tool_choice"] == {"type": "function", "name": "lookup"}
    items = rendered["input"]
    assert [item["type"] for item in items] == [
        "message",
        "reasoning",
        "function_call",
        "function_call_output",
    ]
    assert items[0]["content"][0] == {"type": "input_text", "text": "hello"}
    assert items[0]["content"][1] == {"type": "input_image", "image_url": "https://img.test/a.png"}
    assert items[1]["summary"][0]["text"] == "plan"
    assert items[2]["call_id"] == "call_1"
    assert items[2]["name"] == "lookup"
    assert items[2]["arguments"] == '{"q":"x"}'
    assert items[3] == {
        "type": "function_call_output",
        "call_id": "call_1",
        "output": "tool says hi",
    }

    response_body = {
        "id": "resp_1",
        "object": "response",
        "created_at": 456,
        "status": "completed",
        "model": "gpt-5-up",
        "output": [
            {
                "type": "reasoning",
                "id": "rs_1",
                "summary": [{"type": "summary_text", "text": "thinking"}],
            },
            {
                "type": "message",
                "id": "msg_1",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": "Answer", "annotations": []}],
            },
            {
                "type": "function_call",
                "id": "fc_1",
                "call_id": "call_7",
                "name": "lookup",
                "arguments": '{"q":"z"}',
                "status": "completed",
            },
        ],
        "usage": {
            "input_tokens": 50,
            "output_tokens": 12,
            "total_tokens": 62,
            "input_tokens_details": {"cached_tokens": 10},
        },
    }
    parsed = convert.parse_response(
        "openai_responses", response_body, requested_model="gpt-5"
    )
    assert parsed["id"] == "resp_1"
    assert parsed["created_at"] == 456
    assert parsed["stop_reason"] == "tool_use"
    assert parsed["usage"] == {
        "input_tokens": 40,
        "output_tokens": 12,
        "cache_read_input_tokens": 10,
    }
    assert [b["type"] for b in parsed["content"]] == ["thinking", "text", "tool_use"]
    assert parsed["content"][2]["id"] == "call_7"
    assert parsed["content"][2]["input"] == {"q": "z"}

    rendered_response = convert.render_response(
        "openai_responses", parsed, client_model="gpt-5"
    )
    assert rendered_response["id"] == "resp_1"
    assert rendered_response["object"] == "response"
    assert rendered_response["status"] == "completed"
    assert rendered_response["model"] == "gpt-5"
    assert rendered_response["created_at"] == 456
    assert rendered_response["output_text"] == "Answer"
    output = rendered_response["output"]
    assert [item["type"] for item in output] == ["reasoning", "message", "function_call"]
    assert output[0]["summary"][0]["text"] == "thinking"
    assert output[1]["content"][0] == {
        "type": "output_text",
        "text": "Answer",
        "annotations": [],
    }
    assert output[2]["call_id"] == "call_7"
    assert output[2]["name"] == "lookup"
    assert output[2]["arguments"] == '{"q":"z"}'
    assert rendered_response["usage"] == {
        "input_tokens": 50,
        "output_tokens": 12,
        "total_tokens": 62,
        "input_tokens_details": {"cached_tokens": 10},
    }


def test_gemini_native_parse_render_and_response():
    body = {
        "systemInstruction": {"parts": [{"text": "be brief"}]},
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"text": "weather?"},
                    {"inlineData": {"mimeType": "image/png", "data": "QUJD"}},
                ],
            },
            {
                "role": "model",
                "parts": [
                    {"thought": True, "text": "plan"},
                    {"functionCall": {"name": "get_weather", "args": {"city": "Dhaka"}}},
                ],
            },
            {
                "role": "user",
                "parts": [
                    {"functionResponse": {"name": "get_weather", "response": {"temp": 30}}}
                ],
            },
        ],
        "tools": [
            {
                "functionDeclarations": [
                    {
                        "name": "get_weather",
                        "description": "d",
                        "parameters": {
                            "type": "object",
                            "properties": {"city": {"type": "string"}},
                        },
                    }
                ]
            }
        ],
        "toolConfig": {
            "functionCallingConfig": {
                "mode": "ANY",
                "allowedFunctionNames": ["get_weather"],
            }
        },
        "generationConfig": {
            "temperature": 0.3,
            "topP": 0.9,
            "topK": 5,
            "maxOutputTokens": 300,
            "stopSequences": ["STOP"],
            "thinkingConfig": {"thinkingBudget": 1000},
        },
    }
    canonical = convert.parse_request(
        "gemini_native", body, model="gemini-2.5-pro", stream=True
    )
    assert canonical["model"] == "gemini-2.5-pro"
    assert canonical["stream"] is True
    assert canonical["system"][0]["text"] == "be brief"
    assert canonical["tools"][0]["name"] == "get_weather"
    assert canonical["tool_choice"] == {"mode": "tool", "name": "get_weather"}
    assert canonical["max_tokens"] == 300
    assert canonical["temperature"] == 0.3
    assert canonical["top_p"] == 0.9
    assert canonical["stop"] == ["STOP"]
    assert canonical["extra"]["top_k"] == 5
    assert canonical["extra"]["thinking_config"] == {"thinkingBudget": 1000}
    assert [m["role"] for m in canonical["messages"]] == ["user", "assistant", "tool"]
    assert canonical["messages"][0]["content"][1]["source"]["data"] == "QUJD"
    assistant = canonical["messages"][1]["content"]
    assert [b["type"] for b in assistant] == ["thinking", "tool_use"]
    assert assistant[1]["id"] == "call_1"
    assert assistant[1]["name"] == "get_weather"
    assert assistant[1]["input"] == {"city": "Dhaka"}
    tool_msg = canonical["messages"][2]["content"][0]
    assert tool_msg["tool_use_id"] == "call_1"
    assert tool_msg["content"][0]["text"] == '{"temp":30}'

    rendered = convert.render_request("gemini_native", canonical)
    assert rendered["systemInstruction"] == {"parts": [{"text": "be brief"}]}
    contents = rendered["contents"]
    assert [item["role"] for item in contents] == ["user", "model", "user"]
    assert contents[0]["parts"][0] == {"text": "weather?"}
    assert contents[0]["parts"][1] == {
        "inlineData": {"mimeType": "image/png", "data": "QUJD"}
    }
    assert contents[1]["parts"][0] == {"text": "plan", "thought": True}
    assert contents[1]["parts"][1] == {
        "functionCall": {"name": "get_weather", "args": {"city": "Dhaka"}}
    }
    assert contents[2]["parts"][0] == {
        "functionResponse": {"name": "get_weather", "response": {"temp": 30}}
    }
    assert rendered["tools"][0]["functionDeclarations"][0]["name"] == "get_weather"
    assert rendered["toolConfig"] == {
        "functionCallingConfig": {
            "mode": "ANY",
            "allowedFunctionNames": ["get_weather"],
        }
    }
    assert rendered["generationConfig"] == {
        "temperature": 0.3,
        "topP": 0.9,
        "topK": 5,
        "maxOutputTokens": 300,
        "stopSequences": ["STOP"],
        "thinkingConfig": {"thinkingBudget": 1000},
    }

    response_body = {
        "candidates": [
            {
                "content": {
                    "role": "model",
                    "parts": [
                        {"thought": True, "text": "reason"},
                        {"text": "Sunny"},
                        {"functionCall": {"name": "get_weather", "args": {"city": "Dhaka"}}},
                    ],
                },
                "finishReason": "STOP",
                "index": 0,
            }
        ],
        "usageMetadata": {
            "promptTokenCount": 20,
            "candidatesTokenCount": 8,
            "totalTokenCount": 28,
            "cachedContentTokenCount": 4,
        },
        "modelVersion": "gemini-2.5-pro-up",
        "responseId": "resp_g1",
    }
    parsed = convert.parse_response(
        "gemini_native", response_body, requested_model="gemini-2.5-pro"
    )
    assert parsed["id"] == "resp_g1"
    assert parsed["model"] == "gemini-2.5-pro-up"
    assert parsed["stop_reason"] == "tool_use"
    assert parsed["usage"] == {
        "input_tokens": 16,
        "output_tokens": 8,
        "cache_read_input_tokens": 4,
    }
    assert [b["type"] for b in parsed["content"]] == ["thinking", "text", "tool_use"]
    assert parsed["content"][2]["name"] == "get_weather"
    assert parsed["content"][2]["input"] == {"city": "Dhaka"}

    rendered_response = convert.render_response(
        "gemini_native", parsed, client_model="gemini-2.5-pro"
    )
    candidate = rendered_response["candidates"][0]
    assert candidate["content"]["role"] == "model"
    assert candidate["content"]["parts"][0] == {"text": "reason", "thought": True}
    assert candidate["content"]["parts"][1] == {"text": "Sunny"}
    assert candidate["content"]["parts"][2] == {
        "functionCall": {"name": "get_weather", "args": {"city": "Dhaka"}}
    }
    assert candidate["finishReason"] == "STOP"
    assert rendered_response["usageMetadata"] == {
        "promptTokenCount": 20,
        "candidatesTokenCount": 8,
        "totalTokenCount": 28,
        "cachedContentTokenCount": 4,
    }
    assert rendered_response["modelVersion"] == "gemini-2.5-pro"
    assert rendered_response["responseId"] == "resp_g1"


def test_cross_format_conversions_errors_and_paths():
    anthropic_request = {
        "model": "claude-sonnet-4-5",
        "max_tokens": 512,
        "system": "be helpful",
        "messages": [
            {"role": "user", "content": "what is the weather?"},
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_1",
                        "name": "get_weather",
                        "input": {"city": "Dhaka"},
                    }
                ],
            },
            {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "toolu_1", "content": "Sunny 30C"}
                ],
            },
        ],
        "tools": [
            {
                "name": "get_weather",
                "description": "w",
                "input_schema": {"type": "object", "properties": {"city": {"type": "string"}}},
            }
        ],
    }
    chat_wire = convert.convert_request(
        "anthropic_messages", "openai_chat", anthropic_request, upstream_model="gpt-5"
    )
    assert chat_wire["model"] == "gpt-5"
    assert chat_wire["max_tokens"] == 512
    assert chat_wire["messages"][0] == {"role": "system", "content": "be helpful"}
    assert chat_wire["messages"][1] == {"role": "user", "content": "what is the weather?"}
    assert chat_wire["messages"][2]["role"] == "assistant"
    assert chat_wire["messages"][2]["tool_calls"][0]["function"]["name"] == "get_weather"
    assert chat_wire["messages"][2]["tool_calls"][0]["function"]["arguments"] == '{"city":"Dhaka"}'
    assert chat_wire["messages"][3] == {
        "role": "tool",
        "tool_call_id": "toolu_1",
        "content": "Sunny 30C",
    }
    assert chat_wire["tools"][0]["function"]["name"] == "get_weather"

    chat_response = {
        "id": "chatcmpl_x",
        "object": "chat.completion",
        "created": 10,
        "model": "gpt-5",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "It is sunny."},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14},
    }
    anthropic_wire_response = convert.convert_response(
        "anthropic_messages", "openai_chat", chat_response, requested_model="claude-sonnet-4-5"
    )
    assert anthropic_wire_response["type"] == "message"
    assert anthropic_wire_response["model"] == "claude-sonnet-4-5"
    assert anthropic_wire_response["content"] == [{"type": "text", "text": "It is sunny."}]
    assert anthropic_wire_response["stop_reason"] == "end_turn"
    assert anthropic_wire_response["usage"] == {"input_tokens": 10, "output_tokens": 4}

    responses_wire = convert.convert_response(
        "openai_responses",
        "gemini_native",
        {
            "candidates": [
                {"content": {"role": "model", "parts": [{"text": "Hello"}]}, "finishReason": "STOP"}
            ],
            "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 3},
            "modelVersion": "gemini-2.5-pro",
        },
        requested_model="gpt-5",
    )
    assert responses_wire["object"] == "response"
    assert responses_wire["model"] == "gpt-5"
    assert responses_wire["output_text"] == "Hello"
    assert responses_wire["usage"] == {
        "input_tokens": 12,
        "output_tokens": 3,
        "total_tokens": 15,
    }

    assert error_payload("anthropic_messages", 429, "slow") == {
        "type": "error",
        "error": {"type": "rate_limit_error", "message": "slow"},
    }
    assert error_payload("openai_chat", 401, "bad key")["error"]["type"] == "authentication_error"
    context_error = convert.normalize_error(
        "openai_responses", 400, "This model's maximum context length is 128000 tokens"
    )
    assert context_error["error"]["code"] == "context_length_exceeded"
    gemini_error = error_payload("gemini_native", 403, "denied")
    assert gemini_error == {
        "error": {"code": 403, "message": "denied", "status": "PERMISSION_DENIED"}
    }

    messages_route = convert.classify_path("/v1/messages")
    assert messages_route["client_format"] == "anthropic_messages"
    assert messages_route["operation"] == "messages"
    assert messages_route["mount"] is None

    grok_route = convert.classify_path("/grokbuild/v1/chat/completions")
    assert grok_route["client_format"] == "openai_chat"
    assert grok_route["operation"] == "chat"
    assert grok_route["mount"] == "/grokbuild"

    desktop_route = convert.classify_path("/claude-desktop/v1/messages?x=1")
    assert desktop_route["client_format"] == "anthropic_messages"
    assert desktop_route["mount"] == "/claude-desktop"
    assert desktop_route["path"] == "/v1/messages"

    responses_route = convert.classify_path("/v1/responses")
    assert responses_route["client_format"] == "openai_responses"
    assert responses_route["operation"] == "responses"

    models_route = convert.classify_path("/v1/models")
    assert models_route["operation"] == "models"
    assert models_route["client_format"] is None

    gemini_route = convert.classify_path("/v1beta/models/gemini-2.5-pro:generateContent")
    assert gemini_route["client_format"] == "gemini_native"
    assert gemini_route["model"] == "gemini-2.5-pro"
    assert gemini_route["stream"] is False

    agy_route = convert.classify_path(
        "/agy/v1beta/models/gemini-2.5-pro:streamGenerateContent?alt=sse"
    )
    assert agy_route["client_format"] == "gemini_native"
    assert agy_route["stream"] is True
    assert agy_route["mount"] == "/agy"

    assert convert.classify_path("/unknown") is None
