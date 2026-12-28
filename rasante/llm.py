import configparser
import json
import os
import queue
import socket
import threading
import time
from urllib.parse import urlparse

import requests


class LLMError(RuntimeError):
    pass


class LLMCancelled(Exception):
    pass


class LLMClient:
    """Local OpenAI-compatible transport, with no paid-provider fallback."""

    def __init__(self, base_url=None, model=None):
        self.base_url = (base_url or os.getenv("LOCAL_LLM_URL", "http://127.0.0.1:8088/v1")).rstrip("/")
        if urlparse(self.base_url).hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("LOCAL_LLM_URL deve apontar para loopback (localhost).")
        self.model = model or os.getenv("MODEL_NAME", "local-agent")
        self.timeout = float(os.getenv("LOCAL_LLM_TIMEOUT", "180"))
        self.session = requests.Session()
        self.session.trust_env = False
        self._on_status = None  # notificado enquanto aguarda o modelo carregar

    def _propriedades(self):
        """No roteador leia o preset sem carregar outro modelo só para obter metadados."""
        root = self.base_url.removesuffix("/v1")
        props = self.session.get(root + "/props", timeout=3).json()
        if props.get("role") != "router":
            return props
        modelos = self.session.get(root + "/v1/models", timeout=3).json().get("data", [])
        item = next((m for m in modelos if m.get("id") == self.model), {})
        ini = configparser.ConfigParser(interpolation=None)
        ini.read_string((item.get("status") or {}).get("preset", ""))
        if self.model not in ini:
            return props
        perfil = ini[self.model]
        return {"total_slots": perfil.getint("parallel", 1),
                "n_ctx": perfil.getint("ctx-size", 8192),
                "modalities": {"vision": bool(perfil.get("mmproj"))}}

    def aux_slot(self):
        """Vaga secundaria do llama.cpp (se houver --parallel 2): tarefas laterais nao apagam o cache da conversa."""
        if getattr(self, "_slots", None) is None:
            try:
                self._slots = int(self._propriedades().get("total_slots") or 1)
            except Exception:
                self._slots = 1
        return 1 if self._slots >= 2 else None

    def _request(self, messages, temperature, stream=False, schema=None, tools=None, enable_thinking=True,
                 max_tokens=None, slot=None):
        payload = {"model": self.model, "messages": messages, "temperature": temperature,
                   "stream": stream, "cache_prompt": True,
                   **({"return_progress": True, "stream_options": {"include_usage": True}} if stream else {}),
                   "max_tokens": int(max_tokens or os.getenv("LOCAL_LLM_MAX_TOKENS", "1024"))}
        if slot is not None:
            payload["id_slot"] = slot
        if not enable_thinking:
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        if schema:
            payload["response_format"] = {"type": "json_schema", "json_schema": {
                "name": "action", "strict": True, "schema": schema}}
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        # Enquanto o llama.cpp carrega o modelo ele responde 503 {"error":"Loading model"}.
        # Aguardamos ate LOCAL_LLM_READY_TIMEOUT segundos em vez de falhar de imediato.
        deadline = time.time() + float(os.getenv("LOCAL_LLM_READY_TIMEOUT", "240"))
        waiting = False
        while True:
            try:
                response = self.session.post(self.base_url + "/chat/completions", json=payload,
                                             stream=stream, timeout=(5, self.timeout))
            except requests.RequestException as exc:
                raise LLMError(f"Modelo local indisponível em {self.base_url}. Execute Iniciar_Modelo.ps1. {exc}") from exc

            if response.status_code == 503:
                response.close()
                if time.time() >= deadline:
                    raise LLMError("O modelo local ainda está carregando. Aguarde alguns minutos e tente novamente.")
                if not waiting and self._on_status:
                    self._on_status("Aguardando o modelo carregar…")
                    waiting = True
                time.sleep(2)
                continue

            try:
                response.raise_for_status()
            except requests.RequestException as exc:
                detail = ""
                try:
                    detail = response.text[:300]
                except Exception:
                    pass
                raise LLMError(f"Erro do servidor local ({response.status_code}): {detail or exc}") from exc

            if waiting and self._on_status:
                self._on_status("")
            return response

    def supports_vision(self):
        """True se o llama.cpp foi iniciado com --mmproj (props.modalities.vision)."""
        if getattr(self, "_vision", None) is None:
            try:
                props = self._propriedades()
                self._vision = bool((props.get("modalities") or {}).get("vision"))
            except Exception:
                self._vision = False
        return self._vision

    def context_size(self):
        """Janela de contexto real do servidor (llama.cpp /props); AGENT_CTX ou 8192 se indisponivel."""
        if getattr(self, "_n_ctx", None):
            return self._n_ctx
        n_ctx = int(os.getenv("AGENT_CTX", "0"))
        if not n_ctx:
            try:
                props = self._propriedades()
                n_ctx = int((props.get("default_generation_settings") or {}).get("n_ctx") or props.get("n_ctx") or 0)
            except Exception:
                n_ctx = 0
        self._n_ctx = n_ctx or 8192
        return self._n_ctx

    def chat(self, messages, temperature=0.3, schema=None, aux=False):
        self._on_status = None
        slot = self.aux_slot() if aux else None
        with self._request(messages, temperature, schema=schema, enable_thinking=False, slot=slot) as response:
            try:
                result = response.json()["choices"][0]
                if result.get("finish_reason") == "length":
                    raise LLMError("Resposta excedeu o limite de tokens; nenhuma ação truncada foi executada.")
                return result["message"]["content"]
            except (KeyError, IndexError, ValueError) as exc:
                raise LLMError("Resposta inválida do servidor local.") from exc

    def chat_stream(self, messages, temperature=0.3):
        self._on_status = None
        with self._request(messages, temperature, stream=True, enable_thinking=False) as response:
            for line in response.iter_lines():
                if not line or not line.startswith(b"data:"):
                    continue
                data = line[5:].strip()
                if data == b"[DONE]":
                    break
                event = json.loads(data)
                choices = event.get("choices", [])
                if choices:
                    content = choices[0].get("delta", {}).get("content")
                    if content:
                        yield content

    def _stream_lines(self, request, should_stop):
        """Le o stream em outra thread: assim 'parar' funciona ate enquanto o servidor ainda nao respondeu."""
        q, cancelled, holder = queue.Queue(), threading.Event(), {}

        def reader():
            try:
                with self._request(**request) as response:
                    holder["response"] = response
                    if cancelled.is_set():
                        return
                    for line in response.iter_lines():
                        if cancelled.is_set():
                            return
                        q.put(line)
                q.put(None)
            except Exception as exc:
                if not cancelled.is_set():
                    q.put(exc)

        threading.Thread(target=reader, daemon=True).start()
        while True:
            try:
                item = q.get(timeout=0.1)
            except queue.Empty:
                item = q
            if should_stop and should_stop():
                cancelled.set()
                self._abort(holder.get("response"))
                raise LLMCancelled()
            if item is q:
                continue
            if item is None:
                return
            if isinstance(item, Exception):
                raise item
            yield item

    @staticmethod
    def _abort(response):
        """Fecha o socket: o llama.cpp percebe a desconexao e cancela a geracao."""
        if response is None:
            return
        try:
            response.raw.connection.sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
        try:
            response.close()
        except Exception:
            pass

    def stream_chat(self, messages, tools=None, temperature=0.3, on_thinking=None, on_token=None, enable_thinking=True,
                    on_status=None, max_tokens=None, on_progress=None, should_stop=None):
        """Streams thinking tokens, content tokens, and tool_calls concurrently."""
        self._on_status = on_status
        finish_reason = None
        usage, timings = None, None
        reasoning_parts = []
        content_parts = []
        tool_calls = []
        in_think_tag = False

        try:
            lines = self._stream_lines(
                dict(messages=messages, temperature=temperature, stream=True, tools=tools,
                     enable_thinking=enable_thinking, max_tokens=max_tokens,
                     slot=0 if self.aux_slot() is not None else None), should_stop)
            for line in lines:
                if not line or not line.startswith(b"data:"):
                    continue
                raw = line[5:].strip()
                if raw == b"[DONE]":
                    break
                try:
                    event = json.loads(raw)
                except Exception:
                    continue
                if event.get("prompt_progress") and on_progress:
                    on_progress(event["prompt_progress"])
                usage = event.get("usage") or usage
                timings = event.get("timings") or timings
                choices = event.get("choices", [])
                if not choices:
                    continue
                if choices[0].get("finish_reason"):
                    finish_reason = choices[0]["finish_reason"]
                delta = choices[0].get("delta") or {}

                # 1. Native reasoning_content
                reasoning_chunk = delta.get("reasoning_content")
                if reasoning_chunk:
                    reasoning_parts.append(reasoning_chunk)
                    if on_thinking:
                        on_thinking(reasoning_chunk)

                # 2. Content tokens (handling potential <think> tags if present in content)
                content_chunk = delta.get("content")
                if content_chunk:
                    if "<think>" in content_chunk:
                        in_think_tag = True
                        parts = content_chunk.split("<think>", 1)
                        if parts[0]:
                            content_parts.append(parts[0])
                            if on_token:
                                on_token(parts[0])
                        content_chunk = parts[1]
                    if in_think_tag:
                        if "</think>" in content_chunk:
                            t_parts = content_chunk.split("</think>", 1)
                            reasoning_parts.append(t_parts[0])
                            if on_thinking:
                                on_thinking(t_parts[0])
                            in_think_tag = False
                            after = t_parts[1]
                            if after:
                                content_parts.append(after)
                                if on_token:
                                    on_token(after)
                        else:
                            reasoning_parts.append(content_chunk)
                            if on_thinking:
                                on_thinking(content_chunk)
                    else:
                        content_parts.append(content_chunk)
                        if on_token:
                            on_token(content_chunk)

                # 3. Tool calls delta
                delta_tc = delta.get("tool_calls")
                if delta_tc:
                    for tc in delta_tc:
                        idx = tc.get("index", 0)
                        while len(tool_calls) <= idx:
                            tool_calls.append({"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                        if tc.get("id"):
                            tool_calls[idx]["id"] += tc["id"]
                        fn = tc.get("function", {})
                        if fn.get("name"):
                            tool_calls[idx]["function"]["name"] += fn["name"]
                        if fn.get("arguments"):
                            tool_calls[idx]["function"]["arguments"] += fn["arguments"]

        except LLMCancelled:
            finish_reason = "cancelled"

        return {
            "role": "assistant",
            "reasoning_content": "".join(reasoning_parts),
            "content": "".join(content_parts) if content_parts else None,
            "tool_calls": [tc for tc in tool_calls if tc["function"]["name"]] or None,
            "finish_reason": finish_reason,
            "usage": usage,
            "timings": timings,
        }

    @staticmethod
    def extract_json(text):
        if not text:
            return None
        decoder = json.JSONDecoder()
        for i, char in enumerate(text):
            if char in "{[":
                try:
                    return decoder.raw_decode(text[i:])[0]
                except ValueError:
                    pass
        return None
