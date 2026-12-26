#!/usr/bin/env python3
"""
Módulo de Monitoramento de Rede, Links WAN e Segurança MikroTik (RouterOS v6 & v7)
Suporta:
  - RouterOS v7 REST API (HTTP / HTTPS)
  - RouterOS Binary API (Portas 8728 / 8729 SSL — compatível com v6 e v7)
  - Verificação ICMP Ping / Porta TCP (fallback sem credenciais)
  - Monitoramento de múltiplos Links WAN (Link 1, Link 2, Failover, Queda e Retorno)
  - Detecção de Ataques (Brute-Force SSH/Winbox, Port Scan, Blacklist, DDoS / Flood, Drops no Firewall)
Zero dependências externas (100% Python 3 standard library).
"""

import base64
import hashlib
import json
import platform
import re
import socket
import ssl
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone


IP_REGEX = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
HOST_SAFE_REGEX = re.compile(r"^[a-zA-Z0-9.\-_:]+$")


def _safe_int(val, default=0):
    try:
        if val is None or val == "":
            return default
        return int(float(str(val).strip()))
    except Exception:
        return default


def _safe_float(val, default=0.0):
    try:
        if val is None or val == "":
            return default
        return float(str(val).strip())
    except Exception:
        return default


def _parse_bool(val):
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in ("true", "yes", "1", "on")


def _parse_time_ms(val):
    """Converte strings de latência do RouterOS ('12ms', '12ms340us', '00:00:00.015', '15') para ms float."""
    if val is None:
        return None
    s = str(val).strip().lower()
    if not s or s in ("timeout", "none", ""):
        return None
    try:
        m = re.match(r"^(\d+)ms(?:(\d+)us)?$", s)
        if m:
            ms = float(m.group(1))
            us = float(m.group(2) or 0)
            return round(ms + us / 1000.0, 2)
        m2 = re.match(r"^(\d+)us$", s)
        if m2:
            return round(float(m2.group(1)) / 1000.0, 2)
        if ":" in s:
            parts = s.split(":")
            sec = float(parts[-1])
            return round(sec * 1000.0, 2)
        return round(float(s.replace("ms", "")), 2)
    except Exception:
        return None


def probe_host_tcp(host, port, timeout=3.0):
    """Testa conectividade TCP para um host:porta e mede latência em ms."""
    if not host or not HOST_SAFE_REGEX.match(str(host)):
        return False, None, "Endereço IP/Host inválido"
    start = time.monotonic()
    try:
        with socket.create_connection((str(host), int(port)), timeout=timeout):
            elapsed = round((time.monotonic() - start) * 1000.0, 1)
            return True, elapsed, ""
    except socket.timeout:
        return False, None, f"Tempo limite esgotado em {host}:{port}"
    except Exception as exc:
        return False, None, f"Falha TCP {host}:{port}: {exc}"


def probe_host_icmp(host, count=2, timeout=3):
    """Executa ping ICMP seguro via sistema operacional (Linux/macOS)."""
    if not host or not HOST_SAFE_REGEX.match(str(host)):
        return {"ok": False, "sent": count, "received": 0, "lossPercent": 100, "avgMs": None, "error": "Host inválido"}

    system = platform.system().lower()
    if system == "darwin":
        cmd = ["ping", "-c", str(count), "-W", str(int(timeout * 1000)), str(host)]
    else:
        cmd = ["ping", "-c", str(count), "-W", str(int(timeout)), str(host)]

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout * count + 3)
        out = (proc.stdout or "") + "\n" + (proc.stderr or "")
        loss = 100
        m_loss = re.search(r"(\d+(?:\.\d+)?)%\s+packet loss", out, re.IGNORECASE)
        if m_loss:
            loss = int(round(float(m_loss.group(1))))
        avg_ms = None
        m_rtt = re.search(r"(?:round-trip|rtt)[^=]*=\s*[\d.]+/([\d.]+)/", out, re.IGNORECASE)
        if m_rtt:
            avg_ms = round(float(m_rtt.group(1)), 1)
        elif proc.returncode == 0:
            m_single = re.search(r"time[=<]\s*([\d.]+)\s*ms", out, re.IGNORECASE)
            if m_single:
                avg_ms = round(float(m_single.group(1)), 1)

        received = count if loss == 0 else max(0, int(round(count * (100 - loss) / 100.0)))
        ok = (proc.returncode == 0) or (received > 0)
        return {
            "ok": ok,
            "sent": count,
            "received": received,
            "lossPercent": loss,
            "avgMs": avg_ms,
            "error": "" if ok else "Sem resposta ao ping ICMP"
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "sent": count, "received": 0, "lossPercent": 100, "avgMs": None, "error": "Ping excedeu tempo limite"}
    except Exception as exc:
        return {"ok": False, "sent": count, "received": 0, "lossPercent": 100, "avgMs": None, "error": str(exc)}


# ============================================================
# 1. CLIENTE ROUTEROS REST API (RouterOS v7+ HTTP / HTTPS)
# ============================================================
class MikroTikRestClient:
    def __init__(self, host, port=80, username="admin", password="", use_ssl=False, timeout=6.0):
        self.host = str(host).strip()
        self.port = int(port or (443 if use_ssl else 80))
        self.username = username or "admin"
        self.password = password or ""
        self.use_ssl = bool(use_ssl)
        self.timeout = float(timeout)
        scheme = "https" if self.use_ssl else "http"
        self.base_url = f"{scheme}://{self.host}:{self.port}/rest"
        auth_bytes = f"{self.username}:{self.password}".encode("utf-8")
        self.auth_header = "Basic " + base64.b64encode(auth_bytes).decode("ascii")
        self.ssl_ctx = ssl._create_unverified_context() if self.use_ssl else None

    def _request(self, method, path, payload=None, timeout=None):
        url = f"{self.base_url}/{path.lstrip('/')}"
        headers = {
            "Authorization": self.auth_header,
            "Accept": "application/json",
            "User-Agent": "ServiceDeskPro-NetMon/1.0"
        }
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout, context=self.ssl_ctx) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                if not raw.strip():
                    return []
                return json.loads(raw)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise RuntimeError("Usuário ou senha incorretos no MikroTik (HTTP 401)")
            if e.code == 403:
                raise RuntimeError("Usuário sem permissão de API/REST no MikroTik (HTTP 403)")
            if e.code == 404:
                raise RuntimeError(f"Endpoint REST não encontrado ({path}) — verifique se é RouterOS v7+ com www/www-ssl ativo")
            raise RuntimeError(f"Erro HTTP {e.code} do MikroTik em /{path}")
        except urllib.error.URLError as e:
            raise RuntimeError(f"Não foi possível conectar ao MikroTik {self.host}:{self.port} ({e.reason})")
        except socket.timeout:
            raise RuntimeError(f"Tempo limite esgotado conectando ao MikroTik {self.host}:{self.port}")

    def get_identity(self):
        data = self._request("GET", "system/identity")
        if isinstance(data, dict):
            return data.get("name", "")
        if isinstance(data, list) and data:
            return data[0].get("name", "")
        return ""

    def get_resource(self):
        data = self._request("GET", "system/resource")
        if isinstance(data, list) and data:
            return data[0]
        return data if isinstance(data, dict) else {}

    def get_interfaces(self):
        data = self._request("GET", "interface")
        return data if isinstance(data, list) else []

    def get_routes(self):
        try:
            data = self._request("GET", "ip/route?disabled=false")
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def get_firewall_filter(self):
        try:
            data = self._request("GET", "ip/firewall/filter")
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def get_address_lists(self):
        try:
            data = self._request("GET", "ip/firewall/address-list")
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def get_connections_count(self):
        try:
            res = self._request("POST", "ip/firewall/connection/print", {"count-only": ""}, timeout=4.0)
            if isinstance(res, dict) and "ret" in res:
                return _safe_int(res.get("ret"), 0)
            if isinstance(res, list):
                return len(res)
            return _safe_int(res, 0)
        except Exception:
            return 0

    def get_logs(self):
        try:
            data = self._request("GET", "log")
            if isinstance(data, list):
                return data[-120:]
            return []
        except Exception:
            return []

    def ping(self, address="8.8.8.8", count=3, interface="", routing_table=""):
        payload = {"address": str(address), "count": str(int(count))}
        if interface:
            payload["interface"] = str(interface)
        if routing_table:
            payload["routing-table"] = str(routing_table)
        try:
            rows = self._request("POST", "ping", payload, timeout=max(self.timeout, count * 2.0 + 3.0))
            if not isinstance(rows, list):
                rows = [rows] if isinstance(rows, dict) else []
            sent = len(rows) or int(count)
            received = 0
            times = []
            for r in rows:
                if not isinstance(r, dict):
                    continue
                rec = _safe_int(r.get("received"), -1)
                if rec > 0:
                    received = max(received, rec)
                elif r.get("status") in (None, "") and r.get("time"):
                    received += 1
                t_ms = _parse_time_ms(r.get("avg-rtt") or r.get("time"))
                if t_ms is not None:
                    times.append(t_ms)
            if rows and "sent" in rows[-1]:
                sent = _safe_int(rows[-1].get("sent"), sent)
                received = _safe_int(rows[-1].get("received"), received)
            loss = int(round(((sent - received) / sent) * 100)) if sent > 0 else 100
            avg_ms = round(sum(times) / len(times), 1) if times else None
            return {
                "ok": received > 0,
                "sent": sent,
                "received": received,
                "lossPercent": max(0, min(100, loss)),
                "avgMs": avg_ms,
                "error": "" if received > 0 else "100% de perda de pacotes"
            }
        except Exception as exc:
            return {"ok": False, "sent": int(count), "received": 0, "lossPercent": 100, "avgMs": None, "error": str(exc)}


# ============================================================
# 2. CLIENTE ROUTEROS BINARY API (Portas 8728 / 8729 — v6 & v7)
# ============================================================
class MikroTikBinaryApiClient:
    def __init__(self, host, port=8728, username="admin", password="", use_ssl=False, timeout=6.0):
        self.host = str(host).strip()
        self.port = int(port or (8729 if use_ssl else 8728))
        self.username = username or "admin"
        self.password = password or ""
        self.use_ssl = bool(use_ssl)
        self.timeout = float(timeout)
        self.sock = None

    def connect(self):
        raw_sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        raw_sock.settimeout(self.timeout)
        if self.use_ssl:
            ctx = ssl._create_unverified_context()
            self.sock = ctx.wrap_socket(raw_sock, server_hostname=self.host)
        else:
            self.sock = raw_sock
        self._login()

    def close(self):
        if self.sock:
            try:
                self.sock.close()
            except Exception:
                pass
            self.sock = None

    def _encode_length(self, length):
        if length < 0x80:
            return bytes([length])
        if length < 0x4000:
            length |= 0x8000
            return bytes([(length >> 8) & 0xFF, length & 0xFF])
        if length < 0x200000:
            length |= 0xC00000
            return bytes([(length >> 16) & 0xFF, (length >> 8) & 0xFF, length & 0xFF])
        if length < 0x10000000:
            length |= 0xE0000000
            return bytes([(length >> 24) & 0xFF, (length >> 16) & 0xFF, (length >> 8) & 0xFF, length & 0xFF])
        return bytes([0xF0, (length >> 24) & 0xFF, (length >> 16) & 0xFF, (length >> 8) & 0xFF, length & 0xFF])

    def _recv_exact(self, n):
        buf = bytearray()
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise RuntimeError("Conexão encerrada pelo MikroTik")
            buf.extend(chunk)
        return bytes(buf)

    def _read_length(self):
        c = self._recv_exact(1)[0]
        if (c & 0x80) == 0x00:
            return c
        if (c & 0xC0) == 0x80:
            c2 = self._recv_exact(1)[0]
            return ((c & ~0xC0) << 8) + c2
        if (c & 0xE0) == 0xC0:
            b = self._recv_exact(2)
            return ((c & ~0xE0) << 16) + (b[0] << 8) + b[1]
        if (c & 0xF0) == 0xE0:
            b = self._recv_exact(3)
            return ((c & ~0xF0) << 24) + (b[0] << 16) + (b[1] << 8) + b[2]
        if (c & 0xF8) == 0xF0:
            b = self._recv_exact(4)
            return (b[0] << 24) + (b[1] << 16) + (b[2] << 8) + b[3]
        return 0

    def _write_sentence(self, words):
        out = bytearray()
        for w in words:
            wb = w.encode("utf-8")
            out.extend(self._encode_length(len(wb)))
            out.extend(wb)
        out.append(0)
        self.sock.sendall(bytes(out))

    def _read_sentence(self):
        words = []
        while True:
            length = self._read_length()
            if length == 0:
                return words
            words.append(self._recv_exact(length).decode("utf-8", errors="replace"))

    def talk(self, words):
        self._write_sentence(words)
        rows = []
        done_attrs = {}
        while True:
            sent = self._read_sentence()
            if not sent:
                continue
            reply = sent[0]
            attrs = {}
            for w in sent[1:]:
                if w.startswith("=") and "=" in w[1:]:
                    k, v = w[1:].split("=", 1)
                    attrs[k] = v
            if reply == "!re":
                rows.append(attrs)
            elif reply == "!done":
                done_attrs = attrs
                break
            elif reply == "!trap":
                msg = attrs.get("message", "Erro retornado pela API do MikroTik")
                # consome até !done se vier
                raise RuntimeError(msg)
            elif reply == "!fatal":
                raise RuntimeError("Erro fatal na sessão API do MikroTik")
        return rows, done_attrs

    def _login(self):
        # Tenta login moderno (RouterOS 6.43+ e v7)
        try:
            _, done = self.talk(["/login", f"=name={self.username}", f"=password={self.password}"])
            if "ret" in done:
                # Fallback MD5 para RouterOS < 6.43
                chal = bytes.fromhex(done["ret"])
                md = hashlib.md5()
                md.update(b"\x00" + self.password.encode("utf-8") + chal)
                self.talk(["/login", f"=name={self.username}", f"=response=00{md.hexdigest()}"])
        except RuntimeError as exc:
            raise RuntimeError(f"Falha de autenticação na API MikroTik: {exc}")

    def get_identity(self):
        rows, _ = self.talk(["/system/identity/print"])
        return rows[0].get("name", "") if rows else ""

    def get_resource(self):
        rows, _ = self.talk(["/system/resource/print"])
        return rows[0] if rows else {}

    def get_interfaces(self):
        rows, _ = self.talk(["/interface/print"])
        return rows

    def get_routes(self):
        try:
            rows, _ = self.talk(["/ip/route/print", "?disabled=false"])
            return rows
        except Exception:
            return []

    def get_firewall_filter(self):
        try:
            rows, _ = self.talk(["/ip/firewall/filter/print"])
            return rows
        except Exception:
            return []

    def get_address_lists(self):
        try:
            rows, _ = self.talk(["/ip/firewall/address-list/print"])
            return rows
        except Exception:
            return []

    def get_connections_count(self):
        try:
            _, done = self.talk(["/ip/firewall/connection/print", "=count-only="])
            return _safe_int(done.get("ret"), 0)
        except Exception:
            return 0

    def get_logs(self):
        try:
            rows, _ = self.talk(["/log/print"])
            return rows[-120:]
        except Exception:
            return []

    def ping(self, address="8.8.8.8", count=3, interface="", routing_table=""):
        cmd = ["/ping", f"=address={address}", f"=count={int(count)}"]
        if interface:
            cmd.append(f"=interface={interface}")
        if routing_table:
            cmd.append(f"=routing-table={routing_table}")
        try:
            rows, _ = self.talk(cmd)
            sent = len(rows) or int(count)
            received = 0
            times = []
            for r in rows:
                if r.get("status") in (None, "") and r.get("time"):
                    received += 1
                t_ms = _parse_time_ms(r.get("avg-rtt") or r.get("time"))
                if t_ms is not None:
                    times.append(t_ms)
            if rows and "sent" in rows[-1]:
                sent = _safe_int(rows[-1].get("sent"), sent)
                received = _safe_int(rows[-1].get("received"), received)
            loss = int(round(((sent - received) / sent) * 100)) if sent > 0 else 100
            avg_ms = round(sum(times) / len(times), 1) if times else None
            return {
                "ok": received > 0,
                "sent": sent,
                "received": received,
                "lossPercent": max(0, min(100, loss)),
                "avgMs": avg_ms,
                "error": "" if received > 0 else "100% de perda de pacotes"
            }
        except Exception as exc:
            return {"ok": False, "sent": int(count), "received": 0, "lossPercent": 100, "avgMs": None, "error": str(exc)}


def _create_api_client(router_cfg, timeout=6.0):
    proto = (router_cfg.get("protocol") or "rest_http").lower()
    host = (router_cfg.get("ipAddress") or router_cfg.get("ip_address") or "").strip()
    port = router_cfg.get("port")
    user = router_cfg.get("username") or "admin"
    password = router_cfg.get("password") or ""

    if proto == "rest_http":
        return MikroTikRestClient(host, port or 80, user, password, use_ssl=False, timeout=timeout), False
    if proto == "rest_https":
        return MikroTikRestClient(host, port or 443, user, password, use_ssl=True, timeout=timeout), False
    if proto == "api":
        cli = MikroTikBinaryApiClient(host, port or 8728, user, password, use_ssl=False, timeout=timeout)
        cli.connect()
        return cli, True
    if proto == "api_ssl":
        cli = MikroTikBinaryApiClient(host, port or 8729, user, password, use_ssl=True, timeout=timeout)
        cli.connect()
        return cli, True
    return None, False


# ============================================================
# 3. ANALISADOR DE SEGURANÇA & DETECÇÃO DE ATAQUES
# ============================================================
SUSPICIOUS_LIST_KEYWORDS = (
    "black", "block", "scan", "brute", "ddos", "dos", "attack", "ataque",
    "ban", "drop", "flood", "invas", "suspeit", "malic", "bot", "spam"
)

BRUTE_LOG_PATTERNS = (
    "login failure",
    "authentication failed",
    "invalid user",
    "bad password",
    "failed login",
    "wrong password",
    "access denied"
)

ATTACK_LOG_PATTERNS = (
    "port scan",
    "port_scan",
    "ddos",
    "syn flood",
    "udp flood",
    "flood detected",
    "blacklist",
    "brute",
    "attack",
    "drop"
)


def analyze_security(logs, address_lists, firewall_filters, active_connections, cpu_load, prev_drops_total=0):
    """Analisa sinais reais de ataque no MikroTik: Brute-Force, Port Scan, Blacklist e DDoS/Flood."""
    brute_events = []
    attack_log_events = []
    attacker_ips = {}

    def register_ip(ip, reason, source):
        if not ip or ip.startswith("127.") or ip == "0.0.0.0":
            return
        if ip not in attacker_ips:
            attacker_ips[ip] = {"ip": ip, "reasons": set(), "count": 0, "source": source}
        attacker_ips[ip]["reasons"].add(reason)
        attacker_ips[ip]["count"] += 1

    # 1. Analisa logs recentes do RouterOS
    for entry in (logs or []):
        msg = str(entry.get("message") or "")
        topics = str(entry.get("topics") or "")
        ts = str(entry.get("time") or "")
        low = msg.lower()

        is_brute = any(p in low for p in BRUTE_LOG_PATTERNS)
        is_attack = any(p in low for p in ATTACK_LOG_PATTERNS)
        ips = IP_REGEX.findall(msg)

        if is_brute:
            brute_events.append({
                "time": ts,
                "topics": topics,
                "message": msg,
                "ip": ips[0] if ips else ""
            })
            if ips:
                register_ip(ips[0], "Tentativa de Login Inválido (Brute-Force)", "log")
        elif is_attack and ("firewall" in topics.lower() or "warning" in topics.lower() or "critical" in topics.lower() or "attack" in low or "scan" in low or "flood" in low):
            attack_log_events.append({
                "time": ts,
                "topics": topics,
                "message": msg,
                "ip": ips[0] if ips else ""
            })
            if ips:
                register_ip(ips[0], "Evento de Firewall / Scan", "log")

    # 2. Analisa Firewall Address Lists (blacklists dinâmicas/manuais)
    blacklist_entries = []
    for item in (address_lists or []):
        if _parse_bool(item.get("disabled")):
            continue
        list_name = str(item.get("list") or "")
        addr = str(item.get("address") or "")
        low_name = list_name.lower()
        if any(kw in low_name for kw in SUSPICIOUS_LIST_KEYWORDS):
            blacklist_entries.append({
                "list": list_name,
                "address": addr,
                "comment": str(item.get("comment") or ""),
                "timeout": str(item.get("timeout") or ""),
                "creationTime": str(item.get("creation-time") or "")
            })
            ip_only = addr.split("/")[0]
            label = f"Blacklist ({list_name})"
            if "scan" in low_name:
                label = f"Port Scan ({list_name})"
            elif "ddos" in low_name or "flood" in low_name:
                label = f"DDoS/Flood ({list_name})"
            elif "brute" in low_name or "ssh" in low_name or "winbox" in low_name:
                label = f"Brute-Force ({list_name})"
            register_ip(ip_only, label, "address-list")

    # 3. Analisa contadores de Drop/Reject/Tarpit no Firewall Filter
    drops_total = 0
    top_drop_rules = []
    for rule in (firewall_filters or []):
        if _parse_bool(rule.get("disabled")):
            continue
        action = str(rule.get("action") or "").lower()
        if action in ("drop", "reject", "tarpit"):
            pkts = _safe_int(rule.get("packets"), 0)
            bts = _safe_int(rule.get("bytes"), 0)
            drops_total += pkts
            if pkts > 0:
                top_drop_rules.append({
                    "chain": str(rule.get("chain") or ""),
                    "action": action,
                    "comment": str(rule.get("comment") or f"Regra {rule.get('chain', '')} ({action})"),
                    "packets": pkts,
                    "bytes": bts
                })

    top_drop_rules.sort(key=lambda r: r["packets"], reverse=True)
    drops_delta = 0
    if prev_drops_total and drops_total >= prev_drops_total:
        drops_delta = drops_total - prev_drops_total

    # 4. Consolida classificação de ameaças
    threats = []
    severity_rank = 0  # 0=safe, 1=warning, 2=attack

    brute_count = len(brute_events)
    if brute_count >= 8:
        severity_rank = max(severity_rank, 2)
        threats.append({
            "type": "ATTACK_BRUTEFORCE",
            "severity": "critical",
            "title": f"Ataque de Força Bruta Detectado ({brute_count} tentativas)",
            "details": f"Múltiplas falhas de autenticação detectadas no MikroTik (SSH/Winbox/API).",
            "sourceIp": brute_events[-1].get("ip", "")
        })
    elif brute_count >= 3:
        severity_rank = max(severity_rank, 1)
        threats.append({
            "type": "ATTACK_BRUTEFORCE",
            "severity": "warning",
            "title": f"Tentativas de Invasão / Brute-Force ({brute_count} falhas)",
            "details": "Foram detectadas falhas repetidas de login nos logs do roteador.",
            "sourceIp": brute_events[-1].get("ip", "")
        })

    bl_count = len(blacklist_entries)
    if bl_count > 0:
        has_ddos_or_scan = any(
            any(k in e["list"].lower() for k in ("ddos", "flood", "scan", "attack", "ataque"))
            for e in blacklist_entries
        )
        if bl_count >= 5 or has_ddos_or_scan:
            severity_rank = max(severity_rank, 2)
            threats.append({
                "type": "ATTACK_PORTSCAN",
                "severity": "critical",
                "title": f"Port Scan / IPs Atacantes Bloqueados ({bl_count} IP(s))",
                "details": f"IPs adicionados às listas de bloqueio do firewall ({', '.join(sorted(set(e['list'] for e in blacklist_entries))[:3])}).",
                "sourceIp": blacklist_entries[-1].get("address", "")
            })
        else:
            severity_rank = max(severity_rank, 1)
            threats.append({
                "type": "ATTACK_PORTSCAN",
                "severity": "warning",
                "title": f"{bl_count} IP(s) Suspeito(s) em Blacklist do Firewall",
                "details": f"Listas ativas: {', '.join(sorted(set(e['list'] for e in blacklist_entries))[:3])}.",
                "sourceIp": blacklist_entries[-1].get("address", "")
            })

    if drops_delta >= 5000 or active_connections >= 8000 or (cpu_load >= 90 and drops_delta >= 1000):
        severity_rank = max(severity_rank, 2)
        threats.append({
            "type": "ATTACK_DDOS",
            "severity": "critical",
            "title": "Possível Ataque DDoS / Flood em Andamento!",
            "details": f"Pico anômalo detectado: +{drops_delta} pacotes bloqueados no firewall, {active_connections} conexões ativas, CPU em {cpu_load}%.",
            "sourceIp": ""
        })
    elif drops_delta >= 1500 or active_connections >= 3500:
        severity_rank = max(severity_rank, 1)
        threats.append({
            "type": "ATTACK_FIREWALL",
            "severity": "warning",
            "title": f"Pico de Bloqueios no Firewall (+{drops_delta} pacotes)",
            "details": f"Aumento elevado de pacotes descartados ou conexões ({active_connections} ativas).",
            "sourceIp": ""
        })

    if cpu_load >= 92 and not any(t["type"] == "ATTACK_DDOS" for t in threats):
        severity_rank = max(severity_rank, 1)
        threats.append({
            "type": "CPU_HIGH",
            "severity": "warning",
            "title": f"CPU Crítica no MikroTik ({cpu_load}%)",
            "details": "Uso de processamento acima de 92%, pode indicar tráfego anômalo, loop ou flood na rede.",
            "sourceIp": ""
        })

    security_status = "safe" if severity_rank == 0 else ("warning" if severity_rank == 1 else "attack")

    attackers_list = [
        {
            "ip": v["ip"],
            "reasons": sorted(list(v["reasons"])),
            "count": v["count"],
            "source": v["source"]
        }
        for v in sorted(attacker_ips.values(), key=lambda x: x["count"], reverse=True)[:30]
    ]

    return {
        "securityStatus": security_status,
        "bruteForceCount": brute_count,
        "blacklistCount": bl_count,
        "firewallDropsTotal": drops_total,
        "firewallDropsDelta": drops_delta,
        "threats": threats,
        "attackers": attackers_list,
        "blacklistEntries": blacklist_entries[:40],
        "recentSecurityLogs": (brute_events + attack_log_events)[-25:],
        "topDropRules": top_drop_rules[:8]
    }


# ============================================================
# 4. COLETOR UNIFICADO DE TELEMETRIA DO MIKROTIK
# ============================================================
def collect_router_telemetry(router_cfg, prev_telemetry=None):
    """
    Executa verificação completa em um MikroTik:
    - Conectividade & Acesso (REST API v7, Binary API v6/v7 ou Ping/TCP)
    - Status da Internet & Links WAN configurados (Link 1, Link 2, etc.)
    - Segurança & Detecção de Ataques (Brute-Force, Port Scan, Blacklist, DDoS/Flood)
    """
    now_iso = datetime.now(timezone.utc).isoformat()
    prev_telemetry = prev_telemetry or {}
    proto = (router_cfg.get("protocol") or "rest_http").lower()
    host = (router_cfg.get("ipAddress") or router_cfg.get("ip_address") or "").strip()
    port = _safe_int(router_cfg.get("port"), 80)
    wan_links_cfg = router_cfg.get("wanLinks") or []

    result = {
        "checkedAt": now_iso,
        "isOnline": False,
        "internetStatus": "offline",
        "securityStatus": "unknown",
        "identity": router_cfg.get("identity") or "",
        "routerosVersion": router_cfg.get("routerosVersion") or "",
        "boardName": router_cfg.get("boardName") or "",
        "uptime": "",
        "cpuLoad": 0,
        "memoryPercent": 0.0,
        "activeConnections": 0,
        "firewallDropsTotal": _safe_int(router_cfg.get("firewallDropsTotal"), 0),
        "firewallDropsDelta": 0,
        "blacklistCount": 0,
        "bruteForceCount": 0,
        "lastLatencyMs": None,
        "lastError": "",
        "wanLinks": [],
        "interfaces": [],
        "security": {
            "securityStatus": "unknown",
            "threats": [],
            "attackers": [],
            "blacklistEntries": [],
            "recentSecurityLogs": [],
            "topDropRules": []
        }
    }

    if not host:
        result["lastError"] = "Endereço IP/Host não configurado"
        return result

    # MODO SOMENTE PING / TCP (sem credenciais da API)
    if proto == "ping_only":
        icmp = probe_host_icmp(host, count=2, timeout=2)
        tcp_ok, tcp_ms, tcp_err = (True, icmp["avgMs"], "") if icmp["ok"] else probe_host_tcp(host, port or 8291, timeout=3.0)
        is_up = bool(icmp["ok"] or tcp_ok)
        result["isOnline"] = is_up
        result["lastLatencyMs"] = icmp["avgMs"] if icmp["avgMs"] is not None else tcp_ms
        result["internetStatus"] = "online" if is_up else "offline"
        result["securityStatus"] = "safe" if is_up else "unknown"
        result["lastError"] = "" if is_up else (icmp["error"] or tcp_err or "Roteador inacessível")

        updated_links = []
        for idx, lnk in enumerate(wan_links_cfg):
            target = (lnk.get("pingTarget") or "").strip()
            l_status = "online" if is_up else "offline"
            l_ms = result["lastLatencyMs"]
            l_err = "" if is_up else "Roteador offline"
            if target and target not in ("8.8.8.8", "1.1.1.1"):
                # Se for IP específico do link WAN, testa direto por ICMP
                lp = probe_host_icmp(target, count=2, timeout=2)
                l_status = "online" if lp["ok"] else "offline"
                l_ms = lp["avgMs"]
                l_err = lp["error"]
            prev_st = lnk.get("status", "unknown")
            updated_links.append({
                **lnk,
                "id": lnk.get("id") or f"link-{idx+1}",
                "status": l_status,
                "latencyMs": l_ms,
                "lastError": l_err,
                "lastChangeAt": now_iso if prev_st != l_status else lnk.get("lastChangeAt")
            })
        result["wanLinks"] = updated_links
        if updated_links:
            up_cnt = sum(1 for l in updated_links if l["status"] == "online")
            if up_cnt == len(updated_links):
                result["internetStatus"] = "online"
            elif up_cnt > 0:
                result["internetStatus"] = "degraded"
            else:
                result["internetStatus"] = "offline"
        return result

    # MODO API MIKROTIK (REST v7 ou Binary API v6/v7)
    start_t = time.monotonic()
    client = None
    needs_close = False
    try:
        client, needs_close = _create_api_client(router_cfg, timeout=6.0)
        identity = client.get_identity()
        res_info = client.get_resource()
        result["lastLatencyMs"] = round((time.monotonic() - start_t) * 1000.0, 1)
        result["isOnline"] = True
        result["identity"] = identity or router_cfg.get("name") or host
        result["routerosVersion"] = str(res_info.get("version") or "")
        result["boardName"] = str(res_info.get("board-name") or res_info.get("architecture-name") or "")
        result["uptime"] = str(res_info.get("uptime") or "")
        result["cpuLoad"] = _safe_int(res_info.get("cpu-load"), 0)

        total_mem = _safe_float(res_info.get("total-memory"), 0)
        free_mem = _safe_float(res_info.get("free-memory"), 0)
        if total_mem > 0:
            result["memoryPercent"] = round(((total_mem - free_mem) / total_mem) * 100.0, 1)

        # Interfaces & taxa aproximada de tráfego
        raw_ifaces = client.get_interfaces()
        prev_ifaces_map = {i.get("name"): i for i in (prev_telemetry.get("interfaces") or []) if isinstance(i, dict)}
        prev_ts_str = prev_telemetry.get("checkedAt")
        dt_sec = 0.0
        if prev_ts_str:
            try:
                prev_dt = datetime.fromisoformat(prev_ts_str.replace("Z", "+00:00"))
                dt_sec = max(1.0, (datetime.now(timezone.utc) - prev_dt).total_seconds())
            except Exception:
                dt_sec = 0.0

        interfaces_norm = []
        iface_by_name = {}
        for iface in raw_ifaces:
            name = str(iface.get("name") or "")
            if not name:
                continue
            running = _parse_bool(iface.get("running"))
            disabled = _parse_bool(iface.get("disabled"))
            rx_byte = _safe_int(iface.get("rx-byte"), 0)
            tx_byte = _safe_int(iface.get("tx-byte"), 0)
            rx_mbps = 0.0
            tx_mbps = 0.0
            if dt_sec > 0 and dt_sec <= 600 and name in prev_ifaces_map:
                pr = _safe_int(prev_ifaces_map[name].get("rxByte"), 0)
                pt = _safe_int(prev_ifaces_map[name].get("txByte"), 0)
                if rx_byte >= pr:
                    rx_mbps = round(((rx_byte - pr) * 8.0) / (dt_sec * 1_000_000.0), 2)
                if tx_byte >= pt:
                    tx_mbps = round(((tx_byte - pt) * 8.0) / (dt_sec * 1_000_000.0), 2)

            norm = {
                "name": name,
                "type": str(iface.get("type") or ""),
                "running": running,
                "disabled": disabled,
                "comment": str(iface.get("comment") or ""),
                "linkDowns": _safe_int(iface.get("link-downs"), 0),
                "rxByte": rx_byte,
                "txByte": tx_byte,
                "rxMbps": rx_mbps,
                "txMbps": tx_mbps
            }
            interfaces_norm.append(norm)
            iface_by_name[name.lower()] = norm

        result["interfaces"] = interfaces_norm

        # Avalia Links WAN monitorados
        updated_links = []
        if wan_links_cfg:
            for idx, lnk in enumerate(wan_links_cfg):
                iface_name = (lnk.get("interface") or "").strip()
                ping_target = (lnk.get("pingTarget") or "8.8.8.8").strip()
                routing_mark = (lnk.get("routingMark") or "").strip()
                matched_iface = iface_by_name.get(iface_name.lower()) if iface_name else None

                link_up = False
                latency_ms = None
                err_msg = ""

                if matched_iface:
                    if matched_iface["disabled"]:
                        link_up = False
                        err_msg = f"Interface {iface_name} desabilitada no MikroTik"
                    elif not matched_iface["running"]:
                        link_up = False
                        err_msg = f"Interface {iface_name} sem link físico/PPPoE (DOWN)"
                    else:
                        # Interface UP — confirma saída de internet via ping quando houver pingTarget
                        if ping_target:
                            # Em interfaces ethernet com gateway, pingar via routing-table se informado, ou direto se PPPoE
                            use_iface_for_ping = iface_name if matched_iface["type"] in ("pppoe-out", "l2tp-out", "ovpn-out", "wg", "lte") else ""
                            p_res = client.ping(
                                address=ping_target,
                                count=2,
                                interface=use_iface_for_ping,
                                routing_table=routing_mark
                            )
                            link_up = bool(p_res["ok"])
                            latency_ms = p_res["avgMs"]
                            if not link_up:
                                err_msg = p_res.get("error") or f"Sem resposta de internet ({ping_target})"
                        else:
                            link_up = True
                            latency_ms = result["lastLatencyMs"]
                elif ping_target:
                    # Sem interface específica: testa ping direto pelo roteador
                    p_res = client.ping(address=ping_target, count=2, routing_table=routing_mark)
                    link_up = bool(p_res["ok"])
                    latency_ms = p_res["avgMs"]
                    if not link_up:
                        err_msg = p_res.get("error") or f"Ping falhou para {ping_target}"
                else:
                    err_msg = f"Interface '{iface_name}' não encontrada no MikroTik"

                new_status = "online" if link_up else "offline"
                prev_status = lnk.get("status", "unknown")
                updated_links.append({
                    "id": lnk.get("id") or f"link-{idx+1}",
                    "name": lnk.get("name") or f"Link {idx+1}",
                    "interface": iface_name,
                    "pingTarget": ping_target,
                    "routingMark": routing_mark,
                    "status": new_status,
                    "latencyMs": latency_ms,
                    "rxMbps": matched_iface["rxMbps"] if matched_iface else 0.0,
                    "txMbps": matched_iface["txMbps"] if matched_iface else 0.0,
                    "linkDowns": matched_iface["linkDowns"] if matched_iface else 0,
                    "lastError": err_msg,
                    "lastChangeAt": now_iso if prev_status != new_status else lnk.get("lastChangeAt")
                })

            result["wanLinks"] = updated_links
            up_links = sum(1 for l in updated_links if l["status"] == "online")
            if up_links == len(updated_links):
                result["internetStatus"] = "online"
            elif up_links > 0:
                result["internetStatus"] = "degraded"
            else:
                result["internetStatus"] = "offline"
        else:
            # Nenhum link WAN configurado explicitamente -> faz ping de internet padrão (8.8.8.8) pelo MikroTik
            p_inet = client.ping(address="8.8.8.8", count=2)
            result["internetStatus"] = "online" if p_inet["ok"] else "offline"
            if p_inet["avgMs"] is not None:
                result["lastLatencyMs"] = p_inet["avgMs"]
            if not p_inet["ok"]:
                result["lastError"] = "Roteador acessível na rede, mas sem saída para a Internet (ping 8.8.8.8 falhou)"

        # Coleta dados de segurança & firewall
        fw_filters = client.get_firewall_filter()
        addr_lists = client.get_address_lists()
        conn_count = client.get_connections_count()
        logs = client.get_logs()
        result["activeConnections"] = conn_count

        sec = analyze_security(
            logs=logs,
            address_lists=addr_lists,
            firewall_filters=fw_filters,
            active_connections=conn_count,
            cpu_load=result["cpuLoad"],
            prev_drops_total=_safe_int(router_cfg.get("firewallDropsTotal"), 0)
        )
        result["security"] = sec
        result["securityStatus"] = sec["securityStatus"]
        result["firewallDropsTotal"] = sec["firewallDropsTotal"]
        result["firewallDropsDelta"] = sec["firewallDropsDelta"]
        result["blacklistCount"] = sec["blacklistCount"]
        result["bruteForceCount"] = sec["bruteForceCount"]

    except Exception as exc:
        result["isOnline"] = False
        result["internetStatus"] = "offline"
        result["securityStatus"] = "unknown"
        result["lastError"] = str(exc)
        # Marca links como offline se o próprio roteador ficou inacessível
        result["wanLinks"] = [
            {
                **lnk,
                "status": "offline",
                "lastError": "Roteador inacessível",
                "lastChangeAt": now_iso if lnk.get("status") != "offline" else lnk.get("lastChangeAt")
            }
            for lnk in wan_links_cfg
        ]
    finally:
        if needs_close and client:
            client.close()

    return result


def discover_mikrotik_interfaces(router_cfg):
    """Conecta no MikroTik e retorna identidade + lista de interfaces disponíveis para seleção rápida."""
    client = None
    needs_close = False
    try:
        client, needs_close = _create_api_client(router_cfg, timeout=6.0)
        if not client:
            return {"ok": False, "error": "Modo 'Somente Ping' não suporta descoberta de interfaces via API."}
        identity = client.get_identity()
        res = client.get_resource()
        ifaces = client.get_interfaces()
        items = [
            {
                "name": str(i.get("name") or ""),
                "type": str(i.get("type") or ""),
                "running": _parse_bool(i.get("running")),
                "disabled": _parse_bool(i.get("disabled")),
                "comment": str(i.get("comment") or "")
            }
            for i in ifaces
            if i.get("name")
        ]
        return {
            "ok": True,
            "identity": identity,
            "version": str(res.get("version") or ""),
            "boardName": str(res.get("board-name") or ""),
            "interfaces": items
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    finally:
        if needs_close and client:
            client.close()


def run_router_ping_diagnostic(router_cfg, target="8.8.8.8", interface="", routing_table="", count=4):
    """Executa teste de ping sob demanda a partir do MikroTik (ou servidor no modo ping_only)."""
    proto = (router_cfg.get("protocol") or "rest_http").lower()
    if proto == "ping_only":
        return probe_host_icmp(target or router_cfg.get("ipAddress"), count=count, timeout=3)

    client = None
    needs_close = False
    try:
        client, needs_close = _create_api_client(router_cfg, timeout=8.0)
        return client.ping(address=target or "8.8.8.8", count=count, interface=interface, routing_table=routing_table)
    except Exception as exc:
        return {"ok": False, "sent": count, "received": 0, "lossPercent": 100, "avgMs": None, "error": str(exc)}
    finally:
        if needs_close and client:
            client.close()
