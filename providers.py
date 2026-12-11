import json
import os
import ssl
from http.client import HTTPException as HTTPClientError
from http.client import HTTPSConnection
from pathlib import Path

import truststore
from fastapi import HTTPException

ENV_FILE = Path(__file__).with_name(".env")
tls_context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
DEFAULT_MODEL = "deepseek-ai/DeepSeek-V4.1-Flash"


def read_api_key(variable: str) -> str:
    key = os.getenv(variable, "").strip()
    if key:
        return key
    try:
        for line in ENV_FILE.read_text(encoding="utf-8-sig").splitlines():
            name, separator, value = line.partition("=")
            if separator and name.strip() == variable:
                key = value.strip().strip('"').strip("'")
                break
    except FileNotFoundError:
        pass
    except (OSError, UnicodeError):
        raise HTTPException(status_code=503, detail=f"无法读取 {variable} 配置") from None
    if not key:
        raise HTTPException(status_code=503, detail=f"请配置 {variable}")
    return key


def post_json(
    host: str, path: str, provider: str, key_name: str, payload: dict
) -> tuple[dict, str | None]:
    key = read_api_key(key_name)
    connection = HTTPSConnection(host, timeout=60, context=tls_context)
    try:
        connection.request(
            "POST", path, body=json.dumps(payload).encode("utf-8"),
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        )
        with connection.getresponse() as response:
            trace_id = response.getheader("x-siliconcloud-trace-id")
            if not 200 <= response.status < 300:
                if provider == "Tavily" and response.status in (432, 433):
                    raise HTTPException(status_code=429, detail="Tavily 搜索额度已用完")
                status = response.status if response.status in (400, 404, 429) else 502
                raise HTTPException(
                    status_code=status,
                    detail={"message": f"{provider} 返回 HTTP {response.status}", "trace_id": trace_id},
                )
            result = json.load(response)
    except TimeoutError:
        raise HTTPException(status_code=504, detail=f"{provider} 响应超时") from None
    except (OSError, HTTPClientError, ValueError):
        raise HTTPException(status_code=502, detail=f"{provider} 请求失败") from None
    finally:
        connection.close()
    if not isinstance(result, dict):
        raise HTTPException(status_code=502, detail=f"{provider} 返回了无效的 JSON 对象")
    return result, trace_id


def siliconflow_chat(payload: dict) -> tuple[dict, str | None]:
    return post_json(
        "api.siliconflow.cn", "/v1/chat/completions", "硅基流动", "SILICONFLOW_API_KEY", payload
    )
