"""Explicit wire protocols shared by connection checks and research requests."""
import json
import re
from typing import Any,TypedDict
from urllib.parse import urlsplit


class ChatOptions(TypedDict, total=False):
    use_responses_api: bool
    output_version: str
    store: bool
    use_previous_response_id: bool
    include: list[str]
    extra_body: dict[str, object]
    temperature: float
    reasoning_effort: str

PROTOCOLS = {'chat_completions', 'responses'}
OUTPUT_PARAMETERS = {'max_tokens', 'max_completion_tokens'}
REASONING_EFFORTS = {'none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'}


def resolve_protocol(provider, base_url='', api_protocol=None):
    if api_protocol not in (None, '', 'auto'):
        if api_protocol not in PROTOCOLS:
            raise ValueError('请选择 Chat Completions 或 Responses 接口协议')
        return api_protocol
    url = urlsplit(base_url)
    official = (url.scheme == 'https' and url.hostname == 'api.openai.com'
                and url.port in (None, 443) and url.path.rstrip('/') == '/v1')
    return 'responses' if provider == 'openai_compatible' and official else 'chat_completions'


def request_settings(item):
    """Validate overrides; blanks inherit the connection or provider default."""
    result = {}
    for key, allowed in (('api_protocol', PROTOCOLS), ('output_token_parameter', OUTPUT_PARAMETERS),
                         ('reasoning_effort', REASONING_EFFORTS)):
        value = item.get(key)
        if value in (None, '', 'auto'):
            continue
        if not isinstance(value, str) or value not in allowed:
            raise ValueError('模型接口参数无效：' + key)
        result[key] = value
    return result


def output_field(provider: str, *, api_protocol=None, base_url='', output_token_parameter=None) -> str:
    if resolve_protocol(provider, base_url, api_protocol) == 'responses':
        return 'max_output_tokens'
    if output_token_parameter:
        if output_token_parameter not in OUTPUT_PARAMETERS:
            raise ValueError('无效的输出上限参数')
        return output_token_parameter
    return 'max_tokens' if provider == 'deepseek' else 'max_completion_tokens'


def output_options(provider: str, model, limit: int, **settings) -> dict:
    """Use the provider's actual wire field, preserving existing extra options.

    ChatOpenAI rewrites max_tokens to max_completion_tokens. DeepSeek ignores
    the latter, so extra_body must carry max_tokens after SDK serialization.
    """
    if output_field(provider, **settings) == 'max_tokens':
        extra = dict(getattr(model, 'extra_body', None) or {})
        extra.update((getattr(model, 'kwargs', None) or {}).get('extra_body') or {})
        return {'extra_body': {**extra, 'max_tokens': limit}}
    return {'max_completion_tokens': limit}


def chat_options(provider: str, *, temperature=None, base_url='', api_protocol=None, reasoning_effort=None, reasoning_options=None, cache_options=None) -> ChatOptions:
    protocol = resolve_protocol(provider, base_url, api_protocol)
    options: ChatOptions
    if protocol == 'responses':
        options = {'use_responses_api': True, 'output_version': 'responses/v1',
                   'store': False, 'use_previous_response_id': False,
                   'include': ['reasoning.encrypted_content']}
    elif provider == 'openai_compatible':
        options = {'use_responses_api': False}
    elif provider == 'deepseek':
        options = {'extra_body': {'thinking': {'type': 'disabled'}}}
    elif provider == 'siliconflow':
        options = {'extra_body': {'enable_thinking': False}}
    else:
        raise ValueError('Unsupported chat API type: ' + provider)
    # Do not let SDK model-name heuristics override an explicitly selected
    # protocol, including when a gateway hosts an OpenAI-named model.
    if protocol == 'chat_completions':
        options['use_responses_api'] = False
    if protocol == 'chat_completions' and provider != 'openai_compatible' and temperature is not None:
        options['temperature'] = temperature
    # Never turn reasoning off as an automatic retry after a failed request.
    if reasoning_effort:
        request_settings({'reasoning_effort': reasoning_effort})
        options['reasoning_effort'] = reasoning_effort
    if reasoning_options is not None:
        from .reasoning_capabilities import wire_options
        # New tasks use the validated per-model choice. Default means omitting
        # overrides, rather than secretly forcing thinking off for a provider.
        options.pop('extra_body', None)
        options.pop('reasoning_effort', None)
        reasoning = wire_options(reasoning_options, protocol)
        if reasoning is not None:
            options.update(reasoning)
    from .cache_policy import wire_body
    cache_body = wire_body(cache_options, protocol)
    if cache_body:
        # extra_body works with SDK versions predating prompt_cache_options;
        # keep reasoning controls and legacy max_tokens when binding limits.
        options['extra_body'] = {**options.get('extra_body', {}), **cache_body}
    return options


def config_options(config, *, expansion=False) -> dict[str, Any]:
    prefix = 'expansion_' if expansion else 'agent_'
    return {key: getattr(config, prefix + key, None) for key in ('api_protocol', 'reasoning_effort', 'reasoning_options')} | {
        'base_url': getattr(config, prefix + 'api_base', '') or '',
        # Query expansion has no conversation history to retain for 12 hours.
        'cache_options': None if expansion else getattr(config, 'agent_cache_options', None)}


def normalize_completion(answer, *, require_status=False):
    """Map Responses termination states before existing safety checks."""
    metadata = answer.response_metadata
    status = metadata.get('status')
    if status is None:
        if require_status:
            raise ValueError('responses_missing_completion_event')
        return answer
    if status == 'completed':
        metadata['finish_reason'] = 'tool_calls' if answer.tool_calls or answer.invalid_tool_calls else 'stop'
    elif status == 'incomplete':
        reason = (metadata.get('incomplete_details') or {}).get('reason')
        if reason == 'max_output_tokens':
            metadata['finish_reason'] = 'length'
        elif reason == 'content_filter':
            metadata['finish_reason'] = 'content_filter'
        else:
            raise ValueError('responses_incomplete_unknown_reason')
    else:
        raise ValueError('responses_not_completed')
    return answer


def connection_test_payload(cfg, *, tools=True, limit=1024):
    protocol = resolve_protocol(cfg['provider'], cfg['base_url'], cfg.get('api_protocol'))
    options = chat_options(cfg['provider'], base_url=cfg['base_url'], api_protocol=protocol,
                           reasoning_effort=cfg.get('reasoning_effort'), reasoning_options=cfg.get('reasoning_options'),
                           cache_options=cfg.get('cache_options'))
    prompt = '请调用 zra_connection_check 工具，参数 ok 为 true。' if tools else '请仅回答：连接成功'
    function = {'name': 'zra_connection_check', 'description': '验证科研 Agent 的函数工具调用。',
                'parameters': {'type': 'object', 'properties': {'ok': {'type': 'boolean'}},
                               'required': ['ok'], 'additionalProperties': False}}
    payload = {'model': cfg['model'], 'stream': False,
               output_field(cfg['provider'], api_protocol=protocol,
                            output_token_parameter=cfg.get('output_token_parameter')): limit}
    if protocol == 'responses':
        assert 'include' in options
        payload.update(input=[{'role': 'user', 'content': prompt}], store=False, include=options['include'])
        if tools:
            payload.update(tools=[{'type': 'function', **function}],
                           tool_choice={'type': 'function', 'name': function['name']})
        effort = options.get('reasoning_effort')
        if effort:
            payload['reasoning'] = {'effort': effort}
        payload.update(options.get('extra_body', {}))
        return '/responses', payload
    payload.update(messages=[{'role': 'user', 'content': prompt}], **options.get('extra_body', {}))
    if tools:
        payload.update(tools=[{'type': 'function', 'function': function}],
                       # DeepSeek thinking rejects forced function selection.
                       # Exercise the same automatic selection used by Agent.
                       tool_choice='auto')
    effort = options.get('reasoning_effort')
    if effort:
        payload['reasoning_effort'] = effort
    return '/chat/completions', payload


def test_reply(result, protocol, *, tools=True):
    if protocol == 'responses':
        if result.get('status') != 'completed':
            if (result.get('incomplete_details') or {}).get('reason') == 'max_output_tokens':
                raise ValueError('接口已连通，但测试输出预算不足；此结果不能判定 Key 或工具接口无效。')
            raise ValueError('Responses 请求未完成，请检查服务商返回状态。')
        calls = [c for c in result.get('output', []) if c.get('type') == 'function_call']
        text = ''.join(p.get('text', '') for c in result.get('output', []) if c.get('type') == 'message'
                       for p in c.get('content', []) if p.get('type') == 'output_text')
    else:
        choice = result['choices'][0]
        if choice.get('finish_reason') == 'length':
            raise ValueError('接口已连通，但测试输出预算不足；此结果不能判定 Key 或工具接口无效。')
        calls = [c['function'] for c in choice['message'].get('tool_calls', []) if c.get('type') == 'function']
        text = choice['message'].get('content') or ''
    if tools:
        if (len(calls) != 1 or calls[0].get('name') != 'zra_connection_check'
                or json.loads(calls[0]['arguments']).get('ok') is not True):
            raise ValueError('接口已连通，但未返回有效函数工具调用；请确认模型和接口支持 tools / tool_choice。')
        return {'response': '函数工具调用测试成功', 'tool_calls_supported': True, 'api_protocol': protocol}
    if not text.strip():
        raise ValueError('接口已连通，但模型未返回文本。')
    return {'response': text, 'api_protocol': protocol}


def connection_error(response, secret):
    """Actionable bounded errors, with credentials removed before display."""
    status = response.status_code
    fixed = {401: '服务商拒绝了此 API Key，请检查当前连接的密钥。',
             403: '服务商拒绝访问，请检查模型权限、账户及地区限制。',
             404: '接口或模型不存在，请检查 Base URL、接口协议和模型 ID。',
             429: '服务商限制了频率或额度，请检查账户配额并稍后重试。'}
    message = fixed.get(status, '服务商拒绝了请求。')
    if status in (400, 422):
        try:
            error = response.json().get('error') or {}
            detail = error.get('message', '') if isinstance(error, dict) else ''
            if isinstance(detail, str):
                if secret:
                    detail = detail.replace(secret, '[已隐藏密钥]')
                detail = re.sub(r'(?i)(?:bearer\s+\S+|sk-[\w-]+)', '[已隐藏密钥]', detail)
                detail = re.sub(r'[\x00-\x1f]', ' ', detail)[:500]
                message = '请求参数或接口协议不兼容：' + detail if detail else message
        except (ValueError, TypeError, AttributeError):
            pass
    return f'HTTP {status}：{message}'
