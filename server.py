#!/usr/bin/env python3
"""
Servidor Backend HTTP + Banco de Dados SQLite Relacional (database.db)
Sistema de Chamados Técnicos & SLA para Contrato Fixo.
"""

import json
import os
import re
import sqlite3
import threading
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta
from http.server import SimpleHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from urllib.parse import urlparse

import mikrotik_monitor

DB_PATH = os.environ.get(
    "DB_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "database.db")
)
PORT = int(os.environ.get("PORT", 8080))
HOST = os.environ.get("HOST", "0.0.0.0")


def get_conn():
    conn = sqlite3.connect(DB_PATH, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def init_db():
    """Cria as tabelas no SQLite totalmente zeradas para cadastro do zero."""
    conn = get_conn()
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS contract (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            client_name TEXT DEFAULT '',
            cnpj TEXT DEFAULT '',
            contract_number TEXT DEFAULT '',
            plan_type TEXT DEFAULT 'Contrato Fixo Mensal',
            monthly_hours_quota REAL DEFAULT 0,
            sla_target_percent REAL DEFAULT 95,
            manager_name TEXT DEFAULT '',
            status TEXT DEFAULT 'Ativo',
            admin_user TEXT DEFAULT 'admin',
            admin_password TEXT DEFAULT 'admin123',
            company_name TEXT DEFAULT 'ServiceDesk Pro',
            company_logo TEXT DEFAULT '',
            login_subtitle TEXT DEFAULT 'Portal de Chamados Técnicos & Controle de SLA',
            support_contact TEXT DEFAULT ''
        );
    """)

    # Migração automática de colunas de marca, tema e expediente caso o banco já exista
    existing_cols = [row["name"] for row in cur.execute("PRAGMA table_info(contract);").fetchall()]
    for col_name, default_val in [
        ("company_name", "'ServiceDesk Pro'"),
        ("company_logo", "''"),
        ("login_subtitle", "'Portal de Chamados Técnicos & Controle de SLA'"),
        ("support_contact", "''"),
        ("admin_avatar", "''"),
        ("theme_color", "'indigo'"),
        ("business_hours_start", "'08:00'"),
        ("business_hours_end", "'18:00'"),
        ("business_days", "'1,2,3,4,5'"),
        ("lunch_break_enabled", "1"),
        ("lunch_start", "'12:00'"),
        ("lunch_end", "'13:00'"),
        ("admin_phone", "''"),
        ("whatsapp_enabled", "0"),
        ("whatsapp_api_url", "''"),
        ("whatsapp_api_key", "''"),
        ("whatsapp_instance", "''"),
        ("whatsapp_notify_tech", "1"),
        ("whatsapp_notify_user", "1"),
        ("whatsapp_notify_admin", "1")
    ]:
        if col_name not in existing_cols:
            cur.execute(f"ALTER TABLE contract ADD COLUMN {col_name} TEXT DEFAULT {default_val};")

    # Garante que a linha única de configuração do contrato exista (zerada para preenchimento)
    cur.execute("SELECT COUNT(*) as cnt FROM contract WHERE id = 1;")
    if cur.fetchone()["cnt"] == 0:
        cur.execute("""
            INSERT INTO contract (
                id, client_name, cnpj, contract_number, plan_type,
                monthly_hours_quota, sla_target_percent, manager_name, status,
                admin_user, admin_password, company_name, company_logo, login_subtitle, support_contact,
                admin_avatar, theme_color, business_hours_start, business_hours_end, business_days,
                lunch_break_enabled, lunch_start, lunch_end
            ) VALUES (
                1, '', '', '', 'Contrato Fixo Mensal', 0, 95, '', 'Ativo',
                'admin', 'admin123', 'ServiceDesk Pro', '', 'Portal de Chamados Técnicos & Controle de SLA', '',
                '', 'indigo', '08:00', '18:00', '1,2,3,4,5',
                1, '12:00', '13:00'
            );
        """)

    # Tabela de Clientes de Contrato Fixo (Suporte a Múltiplos Clientes / Contratos)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS clients (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            cnpj TEXT DEFAULT '',
            contract_number TEXT DEFAULT '',
            plan_type TEXT DEFAULT 'Contrato Fixo Mensal',
            monthly_hours_quota REAL DEFAULT 40,
            sla_target_percent REAL DEFAULT 95,
            manager_name TEXT DEFAULT '',
            phone TEXT DEFAULT '',
            status TEXT DEFAULT 'Ativo',
            created_at TEXT NOT NULL
        );
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            password TEXT NOT NULL DEFAULT '123456',
            phone TEXT DEFAULT '',
            department TEXT NOT NULL,
            role TEXT DEFAULT '',
            access_role TEXT DEFAULT 'USER',
            client_id TEXT DEFAULT '',
            is_vip INTEGER DEFAULT 0,
            is_blocked INTEGER DEFAULT 0,
            must_change_password INTEGER DEFAULT 1,
            avatar TEXT DEFAULT '',
            theme_color TEXT DEFAULT 'indigo',
            created_at TEXT NOT NULL
        );
    """)

    # Migração automática de colunas na tabela users caso já exista
    user_cols = [row["name"] for row in cur.execute("PRAGMA table_info(users);").fetchall()]
    if "access_role" not in user_cols:
        cur.execute("ALTER TABLE users ADD COLUMN access_role TEXT DEFAULT 'USER';")
    if "client_id" not in user_cols:
        cur.execute("ALTER TABLE users ADD COLUMN client_id TEXT DEFAULT '';")
    if "is_blocked" not in user_cols:
        cur.execute("ALTER TABLE users ADD COLUMN is_blocked INTEGER DEFAULT 0;")
    if "must_change_password" not in user_cols:
        cur.execute("ALTER TABLE users ADD COLUMN must_change_password INTEGER DEFAULT 1;")
    if "avatar" not in user_cols:
        cur.execute("ALTER TABLE users ADD COLUMN avatar TEXT DEFAULT '';")
    if "theme_color" not in user_cols:
        cur.execute("ALTER TABLE users ADD COLUMN theme_color TEXT DEFAULT 'indigo';")

    cur.execute("""
        CREATE TABLE IF NOT EXISTS problem_types (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            default_sla_hours REAL NOT NULL DEFAULT 4,
            first_response_sla_hours REAL NOT NULL DEFAULT 1,
            priority TEXT NOT NULL DEFAULT 'Média',
            description TEXT DEFAULT ''
        );
    """)

    problem_cols = [row["name"] for row in cur.execute("PRAGMA table_info(problem_types);").fetchall()]
    if "first_response_sla_hours" not in problem_cols:
        cur.execute("ALTER TABLE problem_types ADD COLUMN first_response_sla_hours REAL DEFAULT 1.0;")

    # Tabela de Inventário de Equipamentos (com identificação única por número de série)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS equipment (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            type TEXT NOT NULL DEFAULT 'Desktop',
            serial_number TEXT NOT NULL,
            client_id TEXT DEFAULT '',
            user_id TEXT DEFAULT '',
            notes TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS tickets (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            user_id TEXT NOT NULL,
            client_id TEXT DEFAULT '',
            equipment_id TEXT DEFAULT '',
            problem_type_id TEXT NOT NULL,
            sla_hours REAL NOT NULL,
            first_response_sla_hours REAL DEFAULT 1.0,
            priority TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Aberto',
            technician TEXT DEFAULT 'Aguardando Direcionamento (Admin)',
            hours_spent REAL DEFAULT 0,
            problem_found TEXT DEFAULT '',
            service_performed TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            assigned_at TEXT,
            started_at TEXT,
            first_response_due_at TEXT,
            first_responded_at TEXT,
            due_at TEXT NOT NULL,
            resolved_at TEXT,
            notes_json TEXT DEFAULT '[]'
        );
    """)

    ticket_cols = [row["name"] for row in cur.execute("PRAGMA table_info(tickets);").fetchall()]
    if "client_id" not in ticket_cols:
        cur.execute("ALTER TABLE tickets ADD COLUMN client_id TEXT DEFAULT '';")
    if "equipment_id" not in ticket_cols:
        cur.execute("ALTER TABLE tickets ADD COLUMN equipment_id TEXT DEFAULT '';")
    if "first_response_sla_hours" not in ticket_cols:
        cur.execute("ALTER TABLE tickets ADD COLUMN first_response_sla_hours REAL DEFAULT 1.0;")
    if "first_response_due_at" not in ticket_cols:
        cur.execute("ALTER TABLE tickets ADD COLUMN first_response_due_at TEXT;")
    if "first_responded_at" not in ticket_cols:
        cur.execute("ALTER TABLE tickets ADD COLUMN first_responded_at TEXT;")
    if "problem_found" not in ticket_cols:
        cur.execute("ALTER TABLE tickets ADD COLUMN problem_found TEXT DEFAULT '';")
    if "service_performed" not in ticket_cols:
        cur.execute("ALTER TABLE tickets ADD COLUMN service_performed TEXT DEFAULT '';")
    if "assigned_at" not in ticket_cols:
        cur.execute("ALTER TABLE tickets ADD COLUMN assigned_at TEXT;")
    if "started_at" not in ticket_cols:
        cur.execute("ALTER TABLE tickets ADD COLUMN started_at TEXT;")

    cur.execute("""
        CREATE TABLE IF NOT EXISTS solutions (
            id TEXT PRIMARY KEY,
            ticket_id TEXT DEFAULT '',
            problem_type_id TEXT DEFAULT '',
            title TEXT NOT NULL,
            problem_found TEXT NOT NULL,
            service_performed TEXT NOT NULL,
            technician TEXT DEFAULT '',
            hours_spent REAL DEFAULT 0,
            attachments_json TEXT DEFAULT '[]',
            created_at TEXT NOT NULL
        );
    """)

    sol_cols = [row["name"] for row in cur.execute("PRAGMA table_info(solutions);").fetchall()]
    if "attachments_json" not in sol_cols:
        cur.execute("ALTER TABLE solutions ADD COLUMN attachments_json TEXT DEFAULT '[]';")

    cur.execute("""
        CREATE TABLE IF NOT EXISTS mikrotik_routers (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            client_id TEXT DEFAULT '',
            ip_address TEXT NOT NULL,
            protocol TEXT DEFAULT 'rest_http',
            port INTEGER DEFAULT 80,
            winbox_port INTEGER DEFAULT 8291,
            webfig_url TEXT DEFAULT '',
            username TEXT DEFAULT 'admin',
            password TEXT DEFAULT '',
            wan_links_json TEXT DEFAULT '[]',
            check_interval_sec INTEGER DEFAULT 60,
            alert_whatsapp INTEGER DEFAULT 1,
            enabled INTEGER DEFAULT 1,
            is_online INTEGER DEFAULT 0,
            internet_status TEXT DEFAULT 'unknown',
            security_status TEXT DEFAULT 'unknown',
            routeros_version TEXT DEFAULT '',
            board_name TEXT DEFAULT '',
            identity TEXT DEFAULT '',
            uptime TEXT DEFAULT '',
            cpu_load INTEGER DEFAULT 0,
            memory_percent REAL DEFAULT 0,
            active_connections INTEGER DEFAULT 0,
            firewall_drops_total INTEGER DEFAULT 0,
            firewall_drops_delta INTEGER DEFAULT 0,
            blacklist_count INTEGER DEFAULT 0,
            brute_force_count INTEGER DEFAULT 0,
            last_latency_ms REAL,
            last_error TEXT DEFAULT '',
            last_telemetry_json TEXT DEFAULT '{}',
            last_checked_at TEXT,
            created_at TEXT NOT NULL
        );
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS network_alerts (
            id TEXT PRIMARY KEY,
            router_id TEXT NOT NULL,
            router_name TEXT NOT NULL,
            alert_type TEXT NOT NULL,
            severity TEXT NOT NULL,
            title TEXT NOT NULL,
            details TEXT DEFAULT '',
            source_ip TEXT DEFAULT '',
            link_name TEXT DEFAULT '',
            acknowledged INTEGER DEFAULT 0,
            whatsapp_sent INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        );
    """)

    conn.commit()
    conn.close()


def calculate_business_due(
    start_dt, sla_hours,
    start_time_str="08:00", end_time_str="18:00", business_days_str="1,2,3,4,5",
    lunch_enabled=True, lunch_start_str="12:00", lunch_end_str="13:00"
):
    """Calcula o prazo limite somando apenas os minutos dentro do expediente útil e pulando a pausa de almoço."""
    try:
        sh, sm = map(int, (start_time_str or "08:00").split(":"))
        eh, em = map(int, (end_time_str or "18:00").split(":"))
        allowed_days = [int(x.strip()) for x in (business_days_str or "1,2,3,4,5").split(",") if x.strip().isdigit()]
        if not allowed_days:
            allowed_days = [1, 2, 3, 4, 5]
    except Exception:
        sh, sm, eh, em, allowed_days = 8, 0, 18, 0, [1, 2, 3, 4, 5]

    has_lunch = bool(lunch_enabled)
    if has_lunch:
        try:
            lsh, lsm = map(int, (lunch_start_str or "12:00").split(":"))
            leh, lem = map(int, (lunch_end_str or "13:00").split(":"))
            open_m = sh * 60 + sm
            close_m = eh * 60 + em
            l_open_m = lsh * 60 + lsm
            l_close_m = leh * 60 + lem
            if not (open_m < l_open_m < l_close_m < close_m):
                has_lunch = False
        except Exception:
            has_lunch = False

    curr = start_dt
    if curr.tzinfo is None:
        curr = curr.replace(tzinfo=timezone.utc)

    remaining_minutes = int(float(sla_hours) * 60)
    max_steps = 60 * 24 * 60
    step = 0

    while remaining_minutes > 0 and step < max_steps:
        iso_day = curr.isoweekday()  # 1=Segunda, ..., 7=Domingo
        curr_min = curr.hour * 60 + curr.minute
        open_min = sh * 60 + sm
        close_min = eh * 60 + em

        if iso_day not in allowed_days or curr_min >= close_min:
            curr = (curr + timedelta(days=1)).replace(hour=sh, minute=sm, second=0, microsecond=0)
            step += 1
            continue

        if curr_min < open_min:
            curr = curr.replace(hour=sh, minute=sm, second=0, microsecond=0)
            step += 1
            continue

        if has_lunch:
            l_start = lsh * 60 + lsm
            l_end = leh * 60 + lem

            # Se está dentro do almoço: avança para o término do almoço
            if l_start <= curr_min < l_end:
                curr = curr.replace(hour=leh, minute=lem, second=0, microsecond=0)
                step += 1
                continue

            # Período 1: Manhã (antes do almoço)
            if curr_min < l_start:
                avail = l_start - curr_min
                take = min(remaining_minutes, avail)
                curr += timedelta(minutes=take)
                remaining_minutes -= take
                step += take
                if curr.hour * 60 + curr.minute == l_start and remaining_minutes > 0:
                    curr = curr.replace(hour=leh, minute=lem, second=0, microsecond=0)
                continue

            # Período 2: Tarde (após o almoço)
            if curr_min >= l_end and curr_min < close_min:
                avail = close_min - curr_min
                take = min(remaining_minutes, avail)
                curr += timedelta(minutes=take)
                remaining_minutes -= take
                step += take
                continue
        else:
            avail = close_min - curr_min
            take = min(remaining_minutes, avail)
            curr += timedelta(minutes=take)
            remaining_minutes -= take
            step += take

    return curr


def fetch_full_state():
    conn = get_conn()
    cur = conn.cursor()

    cur.execute("SELECT * FROM contract WHERE id = 1;")
    c_row = cur.fetchone()
    contract = {
        "clientName": c_row["client_name"],
        "cnpj": c_row["cnpj"],
        "contractNumber": c_row["contract_number"],
        "planType": c_row["plan_type"],
        "monthlyHoursQuota": c_row["monthly_hours_quota"],
        "slaTargetPercent": c_row["sla_target_percent"],
        "managerName": c_row["manager_name"],
        "status": c_row["status"],
        "adminUser": c_row["admin_user"] or "admin",
        "adminPassword": c_row["admin_password"] or "admin123",
        "companyName": c_row["company_name"] or "ServiceDesk Pro",
        "companyLogo": c_row["company_logo"] or "",
        "loginSubtitle": c_row["login_subtitle"] or "Portal de Chamados Técnicos & Controle de SLA",
        "supportContact": c_row["support_contact"] or "",
        "adminAvatar": c_row["admin_avatar"] if "admin_avatar" in c_row.keys() else "",
        "themeColor": (c_row["theme_color"] if "theme_color" in c_row.keys() else "indigo") or "indigo",
        "businessHoursStart": (c_row["business_hours_start"] if "business_hours_start" in c_row.keys() else "08:00") or "08:00",
        "businessHoursEnd": (c_row["business_hours_end"] if "business_hours_end" in c_row.keys() else "18:00") or "18:00",
        "businessDays": (c_row["business_days"] if "business_days" in c_row.keys() else "1,2,3,4,5") or "1,2,3,4,5",
        "lunchBreakEnabled": bool(c_row["lunch_break_enabled"]) if ("lunch_break_enabled" in c_row.keys() and c_row["lunch_break_enabled"] is not None) else True,
        "lunchStart": (c_row["lunch_start"] if "lunch_start" in c_row.keys() else "12:00") or "12:00",
        "lunchEnd": (c_row["lunch_end"] if "lunch_end" in c_row.keys() else "13:00") or "13:00",
        "adminPhone": (c_row["admin_phone"] if "admin_phone" in c_row.keys() else "") or "",
        "whatsappEnabled": bool(c_row["whatsapp_enabled"]) if ("whatsapp_enabled" in c_row.keys() and c_row["whatsapp_enabled"] is not None) else False,
        "whatsappApiUrl": (c_row["whatsapp_api_url"] if "whatsapp_api_url" in c_row.keys() else "") or "",
        "whatsappApiKey": (c_row["whatsapp_api_key"] if "whatsapp_api_key" in c_row.keys() else "") or "",
        "whatsappInstance": (c_row["whatsapp_instance"] if "whatsapp_instance" in c_row.keys() else "") or "",
        "whatsappNotifyTech": bool(c_row["whatsapp_notify_tech"]) if ("whatsapp_notify_tech" in c_row.keys() and c_row["whatsapp_notify_tech"] is not None) else True,
        "whatsappNotifyUser": bool(c_row["whatsapp_notify_user"]) if ("whatsapp_notify_user" in c_row.keys() and c_row["whatsapp_notify_user"] is not None) else True,
        "whatsappNotifyAdmin": bool(c_row["whatsapp_notify_admin"]) if ("whatsapp_notify_admin" in c_row.keys() and c_row["whatsapp_notify_admin"] is not None) else True
    }

    cur.execute("SELECT * FROM clients ORDER BY created_at DESC;")
    clients = [
        {
            "id": r["id"],
            "name": r["name"],
            "cnpj": r["cnpj"] or "",
            "contractNumber": r["contract_number"] or "",
            "planType": r["plan_type"] or "Contrato Fixo Mensal",
            "monthlyHoursQuota": float(r["monthly_hours_quota"] or 0),
            "slaTargetPercent": float(r["sla_target_percent"] or 95),
            "managerName": r["manager_name"] or "",
            "phone": r["phone"] or "",
            "status": r["status"] or "Ativo",
            "createdAt": r["created_at"]
        }
        for r in cur.fetchall()
    ]

    cur.execute("SELECT * FROM equipment ORDER BY created_at DESC;")
    equipment = [
        {
            "id": r["id"],
            "name": r["name"],
            "type": r["type"],
            "serialNumber": r["serial_number"],
            "clientId": (r["client_id"] if "client_id" in r.keys() else "") or "",
            "userId": (r["user_id"] if "user_id" in r.keys() else "") or "",
            "notes": (r["notes"] if "notes" in r.keys() else "") or "",
            "createdAt": r["created_at"]
        }
        for r in cur.fetchall()
    ]

    cur.execute("SELECT * FROM users ORDER BY created_at DESC;")
    users = [
        {
            "id": r["id"],
            "name": r["name"],
            "email": r["email"],
            "password": r["password"],
            "phone": r["phone"],
            "department": r["department"],
            "role": r["role"],
            "accessRole": r["access_role"] or "USER",
            "clientId": (r["client_id"] if "client_id" in r.keys() else "") or "",
            "isVip": bool(r["is_vip"]),
            "isBlocked": bool(r["is_blocked"]) if "is_blocked" in r.keys() else False,
            "mustChangePassword": bool(r["must_change_password"]) if "must_change_password" in r.keys() and r["must_change_password"] is not None else True,
            "avatar": (r["avatar"] if "avatar" in r.keys() else "") or "",
            "themeColor": (r["theme_color"] if "theme_color" in r.keys() else "indigo") or "indigo",
            "createdAt": r["created_at"]
        }
        for r in cur.fetchall()
    ]

    cur.execute("SELECT * FROM problem_types ORDER BY rowid ASC;")
    problem_types = [
        {
            "id": r["id"],
            "name": r["name"],
            "category": r["category"],
            "defaultSlaHours": r["default_sla_hours"],
            "firstResponseSlaHours": float(r["first_response_sla_hours"] if "first_response_sla_hours" in r.keys() and r["first_response_sla_hours"] is not None else 1.0),
            "priority": r["priority"],
            "description": r["description"]
        }
        for r in cur.fetchall()
    ]

    cur.execute("SELECT * FROM tickets ORDER BY created_at DESC;")
    tickets = [
        {
            "id": r["id"],
            "title": r["title"],
            "description": r["description"],
            "userId": r["user_id"],
            "clientId": (r["client_id"] if "client_id" in r.keys() else "") or "",
            "equipmentId": (r["equipment_id"] if "equipment_id" in r.keys() else "") or "",
            "problemTypeId": r["problem_type_id"],
            "slaHours": r["sla_hours"],
            "firstResponseSlaHours": float(r["first_response_sla_hours"] if "first_response_sla_hours" in r.keys() and r["first_response_sla_hours"] is not None else 1.0),
            "priority": r["priority"],
            "status": r["status"],
            "technician": r["technician"],
            "hoursSpent": r["hours_spent"],
            "problemFound": (r["problem_found"] if "problem_found" in r.keys() else "") or "",
            "servicePerformed": (r["service_performed"] if "service_performed" in r.keys() else "") or "",
            "createdAt": r["created_at"],
            "assignedAt": r["assigned_at"] if "assigned_at" in r.keys() else None,
            "startedAt": r["started_at"] if "started_at" in r.keys() else None,
            "firstResponseDueAt": r["first_response_due_at"] if "first_response_due_at" in r.keys() else None,
            "firstRespondedAt": r["first_responded_at"] if "first_responded_at" in r.keys() else None,
            "dueAt": r["due_at"],
            "resolvedAt": r["resolved_at"],
            "notes": json.loads(r["notes_json"] or "[]")
        }
        for r in cur.fetchall()
    ]

    cur.execute("SELECT * FROM solutions ORDER BY created_at DESC;")
    solutions = [
        {
            "id": r["id"],
            "ticketId": r["ticket_id"] or "",
            "problemTypeId": r["problem_type_id"] or "",
            "title": r["title"],
            "problemFound": r["problem_found"],
            "servicePerformed": r["service_performed"],
            "technician": r["technician"] or "",
            "hoursSpent": float(r["hours_spent"] or 0),
            "attachments": json.loads((r["attachments_json"] if "attachments_json" in r.keys() else "[]") or "[]"),
            "createdAt": r["created_at"]
        }
        for r in cur.fetchall()
    ]

    cur.execute("SELECT * FROM mikrotik_routers ORDER BY created_at DESC;")
    network_routers = [
        {
            "id": r["id"],
            "name": r["name"],
            "clientId": r["client_id"] or "",
            "ipAddress": r["ip_address"],
            "protocol": r["protocol"] or "rest_http",
            "port": int(r["port"] or 80),
            "winboxPort": int(r["winbox_port"] or 8291),
            "webfigUrl": r["webfig_url"] or "",
            "username": r["username"] or "admin",
            "hasPassword": bool(r["password"]),
            "wanLinks": json.loads(r["wan_links_json"] or "[]"),
            "checkIntervalSec": int(r["check_interval_sec"] or 60),
            "alertWhatsapp": bool(r["alert_whatsapp"]),
            "enabled": bool(r["enabled"]),
            "isOnline": bool(r["is_online"]),
            "internetStatus": r["internet_status"] or "unknown",
            "securityStatus": r["security_status"] or "unknown",
            "routerosVersion": r["routeros_version"] or "",
            "boardName": r["board_name"] or "",
            "identity": r["identity"] or "",
            "uptime": r["uptime"] or "",
            "cpuLoad": int(r["cpu_load"] or 0),
            "memoryPercent": float(r["memory_percent"] or 0),
            "activeConnections": int(r["active_connections"] or 0),
            "firewallDropsTotal": int(r["firewall_drops_total"] or 0),
            "firewallDropsDelta": int(r["firewall_drops_delta"] or 0),
            "blacklistCount": int(r["blacklist_count"] or 0),
            "bruteForceCount": int(r["brute_force_count"] or 0),
            "lastLatencyMs": r["last_latency_ms"],
            "lastError": r["last_error"] or "",
            "lastTelemetry": json.loads(r["last_telemetry_json"] or "{}"),
            "lastCheckedAt": r["last_checked_at"],
            "createdAt": r["created_at"]
        }
        for r in cur.fetchall()
    ]

    cur.execute("SELECT * FROM network_alerts ORDER BY created_at DESC LIMIT 80;")
    network_alerts = [
        {
            "id": r["id"],
            "routerId": r["router_id"],
            "routerName": r["router_name"],
            "alertType": r["alert_type"],
            "severity": r["severity"],
            "title": r["title"],
            "details": r["details"] or "",
            "sourceIp": r["source_ip"] or "",
            "linkName": r["link_name"] or "",
            "acknowledged": bool(r["acknowledged"]),
            "whatsappSent": bool(r["whatsapp_sent"]),
            "createdAt": r["created_at"]
        }
        for r in cur.fetchall()
    ]

    conn.close()
    return {
        "contract": contract,
        "clients": clients,
        "users": users,
        "equipment": equipment,
        "problemTypes": problem_types,
        "tickets": tickets,
        "solutions": solutions,
        "networkRouters": network_routers,
        "networkAlerts": network_alerts
    }


def normalize_phone_whatsapp(phone_str):
    """Higieniza número de telefone e adiciona código 55 do Brasil se necessário."""
    if not phone_str:
        return ""
    digits = re.sub(r"\D", "", str(phone_str))
    if not digits:
        return ""
    # Se tem 10 ou 11 dígitos (DDD + número), prefixa com 55 (Brasil)
    if len(digits) in (10, 11):
        digits = "55" + digits
    return digits


def send_whatsapp_raw(api_url, api_key, instance, phone, message):
    """
    Envia mensagem via HTTP para a API de WhatsApp (suporta Evolution API, Z-API ou Webhook genérico).
    """
    phone_clean = normalize_phone_whatsapp(phone)
    if not phone_clean or not api_url or not message:
        return False, "Número ou URL não informada"

    base_url = api_url.rstrip("/")

    # Monta URL e Headers conforme o formato especificado
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "User-Agent": "ServiceDeskPro-WhatsApp/1.0"
    }
    if api_key:
        headers["apikey"] = api_key
        headers["Authorization"] = f"Bearer {api_key}"
        headers["Client-Token"] = api_key

    # Se a URL não apontar para endpoint final, infere o padrão Evolution API
    target_url = base_url
    if not any(k in base_url for k in ["/message/sendText", "/send-message", "/send-text", "/webhook"]):
        inst_slug = instance or "default"
        target_url = f"{base_url}/message/sendText/{inst_slug}"

    payload_data = {
        "number": phone_clean,
        "phone": phone_clean,
        "to": phone_clean,
        "text": message,
        "message": message,
        "textMessage": {"text": message}
    }

    try:
        req = urllib.request.Request(
            target_url,
            data=json.dumps(payload_data).encode("utf-8"),
            headers=headers,
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=10.0) as resp:
            resp_code = resp.getcode()
            return True, f"HTTP {resp_code}"
    except Exception as exc:
        print(f"[WhatsApp] Falha ao enviar para {phone_clean} em {target_url}: {exc}")
        return False, str(exc)


def trigger_whatsapp_event_async(event_type, ticket_info):
    """Dispara notificações de WhatsApp em segundo plano sem travar a requisição do usuário."""
    t = threading.Thread(
        target=_process_whatsapp_notifications,
        args=(event_type, ticket_info),
        daemon=True
    )
    t.start()


def _process_whatsapp_notifications(event_type, ticket_info):
    try:
        conn = get_conn()
        cur = conn.cursor()
        cur.execute("SELECT * FROM contract WHERE id = 1;")
        c_row = cur.fetchone()
        if not c_row:
            conn.close()
            return

        enabled = bool(c_row["whatsapp_enabled"]) if "whatsapp_enabled" in c_row.keys() and c_row["whatsapp_enabled"] is not None else False
        if not enabled:
            conn.close()
            return

        api_url = (c_row["whatsapp_api_url"] if "whatsapp_api_url" in c_row.keys() else "") or ""
        api_key = (c_row["whatsapp_api_key"] if "whatsapp_api_key" in c_row.keys() else "") or ""
        instance = (c_row["whatsapp_instance"] if "whatsapp_instance" in c_row.keys() else "") or ""
        notify_tech = bool(c_row["whatsapp_notify_tech"]) if "whatsapp_notify_tech" in c_row.keys() and c_row["whatsapp_notify_tech"] is not None else True
        notify_user = bool(c_row["whatsapp_notify_user"]) if "whatsapp_notify_user" in c_row.keys() and c_row["whatsapp_notify_user"] is not None else True
        notify_admin = bool(c_row["whatsapp_notify_admin"]) if "whatsapp_notify_admin" in c_row.keys() and c_row["whatsapp_notify_admin"] is not None else True
        admin_phone = (c_row["admin_phone"] if "admin_phone" in c_row.keys() else "") or ""
        company = c_row["company_name"] or "ServiceDesk Pro"

        tid = ticket_info.get("id") or ""
        title = ticket_info.get("title") or ""
        status = ticket_info.get("status") or "Aberto"
        technician = ticket_info.get("technician") or ""
        user_id = ticket_info.get("userId") or ""
        priority = ticket_info.get("priority") or "Média"
        problem_found = ticket_info.get("problemFound") or ""
        service_perf = ticket_info.get("servicePerformed") or ""

        # Busca dados do solicitante
        user_phone = ""
        user_name = "Solicitante"
        if user_id:
            cur.execute("SELECT name, phone FROM users WHERE id = ?;", (user_id,))
            u_row = cur.fetchone()
            if u_row:
                user_name = u_row["name"] or "Solicitante"
                user_phone = u_row["phone"] or ""

        # Busca telefone do técnico designado
        tech_phone = ""
        if technician and technician.lower() not in ("", "aguardando direcionamento (admin)", "aguardando atribuição", "não atribuído", "fila técnica geral"):
            cur.execute("SELECT phone FROM users WHERE LOWER(name) = LOWER(?);", (technician,))
            t_row = cur.fetchone()
            if t_row and t_row["phone"]:
                tech_phone = t_row["phone"]
            else:
                cur.execute("SELECT phone FROM users WHERE LOWER(name) LIKE ?;", (f"%{technician.lower()}%",))
                t_row2 = cur.fetchone()
                if t_row2 and t_row2["phone"]:
                    tech_phone = t_row2["phone"]

        conn.close()

        # Montagem e envio das mensagens por tipo de evento
        if event_type == "NEW_TICKET":
            # 1. Avisa o Administrador
            if notify_admin and admin_phone:
                msg_admin = (
                    f"🔔 *NOVO CHAMADO ABERTO — {company}*\n\n"
                    f"📌 *Protocolo:* {tid}\n"
                    f"📝 *Título:* {title}\n"
                    f"👤 *Solicitante:* {user_name}\n"
                    f"⚡ *Prioridade:* {priority}\n\n"
                    f"Acesse o painel para triagem e direcionamento."
                )
                send_whatsapp_raw(api_url, api_key, instance, admin_phone, msg_admin)

            # 2. Confirmação ao Solicitante
            if notify_user and user_phone:
                msg_user = (
                    f"✅ *CHAMADO REGISTRADO COM SUCESSO — {company}*\n\n"
                    f"Olá, *{user_name}*! Seu chamado foi recebido pela nossa equipe de suporte:\n\n"
                    f"📌 *Protocolo:* {tid}\n"
                    f"📝 *Assunto:* {title}\n"
                    f"⏳ *Status:* Aberto (Aguardando Atendimento)\n\n"
                    f"Você receberá atualizações automáticas por aqui."
                )
                send_whatsapp_raw(api_url, api_key, instance, user_phone, msg_user)

            # 3. Se já abriu direcionado para um técnico
            if notify_tech and tech_phone:
                msg_tech = (
                    f"👨‍🔧 *NOVO CHAMADO DIRECIONADO A VOCÊ — {company}*\n\n"
                    f"Olá, *{technician}*! Um novo chamado foi atribuído a você:\n\n"
                    f"📌 *Protocolo:* {tid}\n"
                    f"📝 *Título:* {title}\n"
                    f"👤 *Solicitante:* {user_name}\n"
                    f"⚡ *Prioridade:* {priority}\n\n"
                    f"Acesse o sistema para dar o aceite e iniciar o atendimento."
                )
                send_whatsapp_raw(api_url, api_key, instance, tech_phone, msg_tech)

        elif event_type == "ASSIGNED_TECH":
            # 1. Alerta ao Técnico
            if notify_tech and tech_phone:
                msg_tech = (
                    f"👨‍🔧 *CHAMADO DIRECIONADO — {company}*\n\n"
                    f"Olá, *{technician}*! O chamado *{tid}* foi direcionado a você:\n\n"
                    f"📝 *Título:* {title}\n"
                    f"👤 *Solicitante:* {user_name}\n"
                    f"⚡ *Prioridade:* {priority}\n\n"
                    f"👉 Acesse o ServiceDesk para aceitar e iniciar o atendimento."
                )
                send_whatsapp_raw(api_url, api_key, instance, tech_phone, msg_tech)

            # 2. Notifica o Solicitante que o chamado foi direcionado
            if notify_user and user_phone:
                msg_user = (
                    f"👨‍💻 *SEU CHAMADO FOI DIRECIONADO — {company}*\n\n"
                    f"Olá, *{user_name}*! O chamado *{tid}* ({title}) foi atribuído ao técnico:\n\n"
                    f"👨‍🔧 *Técnico Responsável:* {technician}\n"
                    f"⏳ *Status:* Aberto (Aguardando Aceite do Técnico)\n\n"
                    f"Logo o atendimento será iniciado."
                )
                send_whatsapp_raw(api_url, api_key, instance, user_phone, msg_user)

        elif event_type == "TICKET_STARTED":
            # Avisa o Solicitante que o técnico deu início ao atendimento
            if notify_user and user_phone:
                msg_user = (
                    f"▶️ *ATENDIMENTO INICIADO — {company}*\n\n"
                    f"Olá, *{user_name}*! O técnico *{technician}* deu início ao atendimento do seu chamado:\n\n"
                    f"📌 *Protocolo:* {tid}\n"
                    f"📝 *Assunto:* {title}\n"
                    f"🚀 *Status:* Em Atendimento\n\n"
                    f"Nossa equipe está cuidando da sua solicitação!"
                )
                send_whatsapp_raw(api_url, api_key, instance, user_phone, msg_user)

        elif event_type == "TICKET_RESOLVED":
            # 1. Avisa o Solicitante da conclusão com laudo do serviço
            if notify_user and user_phone:
                laudo_texto = f"\n🛠️ *Serviço Realizado:* {service_perf}" if service_perf else ""
                diag_texto = f"\n🔍 *Diagnóstico:* {problem_found}" if problem_found else ""
                msg_user = (
                    f"🎉 *CHAMADO CONCLUÍDO COM SUCESSO — {company}*\n\n"
                    f"Olá, *{user_name}*! Seu chamado foi finalizado:\n\n"
                    f"📌 *Protocolo:* {tid}\n"
                    f"📝 *Assunto:* {title}\n"
                    f"👨‍🔧 *Atendido por:* {technician or 'Equipe Técnica'}\n"
                    f"✅ *Status:* Resolvido / Finalizado{diag_texto}{laudo_texto}\n\n"
                    f"Agradecemos o contato!"
                )
                send_whatsapp_raw(api_url, api_key, instance, user_phone, msg_user)

            # 2. Avisa o Administrador
            if notify_admin and admin_phone:
                hours = ticket_info.get("hoursSpent", 0)
                msg_admin = (
                    f"✅ *CHAMADO FINALIZADO — {company}*\n\n"
                    f"📌 *Protocolo:* {tid} ({title})\n"
                    f"👤 *Solicitante:* {user_name}\n"
                    f"👨‍🔧 *Técnico:* {technician}\n"
                    f"⏱️ *Horas Apontadas:* {hours}h"
                )
                send_whatsapp_raw(api_url, api_key, instance, admin_phone, msg_admin)

    except Exception as e:
        print(f"[WhatsApp] Erro interno no worker assíncrono: {e}")


# ============================================================
# MONITORAMENTO DE REDE MIKROTIK & ALERTAS DE QUEDA / ATAQUE
# ============================================================
_NETWORK_ALERT_COOLDOWN = {}
_NETWORK_CHECK_LOCK = threading.Lock()


def _send_network_whatsapp_async(alert_id, router_name, ip_address, severity, title, details, source_ip=""):
    """Envia alerta crítico de rede (queda de link ou ataque) no WhatsApp do Administrador em segundo plano."""
    def _worker():
        try:
            conn = get_conn()
            cur = conn.cursor()
            cur.execute("SELECT * FROM contract WHERE id = 1;")
            c = cur.fetchone()
            conn.close()
            if not c or not bool(c["whatsapp_enabled"]):
                return
            api_url = (c["whatsapp_api_url"] or "").strip()
            api_key = (c["whatsapp_api_key"] or "").strip()
            instance = (c["whatsapp_instance"] or "").strip()
            admin_phone = (c["admin_phone"] or "").strip()
            company = c["company_name"] or "ServiceDesk Pro"
            if not api_url or not admin_phone:
                return

            emoji = "🚨" if severity == "critical" else ("⚠️" if severity == "warning" else "✅")
            src_line = f"\n🎯 *IP Origem / Atacante:* {source_ip}" if source_ip else ""
            msg = (
                f"{emoji} *ALERTA DE REDE MIKROTIK — {company}*\n\n"
                f"📡 *Roteador:* {router_name} ({ip_address})\n"
                f"📌 *Evento:* {title}\n"
                f"📝 *Detalhes:* {details}{src_line}\n"
                f"⏰ *Horário:* {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}\n\n"
                f"👉 Acesse o painel Administrador → Monitoramento de Rede."
            )
            ok, _ = send_whatsapp_raw(api_url, api_key, instance, admin_phone, msg)
            if ok and alert_id:
                c2 = get_conn()
                c2.execute("UPDATE network_alerts SET whatsapp_sent = 1 WHERE id = ?;", (alert_id,))
                c2.commit()
                c2.close()
        except Exception as exc:
            print(f"[NetMon WhatsApp] Erro ao enviar alerta: {exc}")

    threading.Thread(target=_worker, daemon=True).start()


def create_network_alert(cur, router_id, router_name, ip_address, alert_type, severity, title, details="", source_ip="", link_name="", send_whatsapp=True, cooldown_sec=0):
    """Registra incidente de rede no SQLite e dispara WhatsApp ao Admin respeitando cooldown anti-spam."""
    now_ts = time.time()
    cd_key = (router_id, alert_type, link_name or "")
    if cooldown_sec > 0:
        last_t = _NETWORK_ALERT_COOLDOWN.get(cd_key, 0)
        if (now_ts - last_t) < cooldown_sec:
            return None
    _NETWORK_ALERT_COOLDOWN[cd_key] = now_ts

    aid = f"nalert-{int(now_ts * 1000)}-{abs(hash((router_id, alert_type, title))) % 10000}"
    now_iso = datetime.now(timezone.utc).isoformat()
    cur.execute("""
        INSERT INTO network_alerts (
            id, router_id, router_name, alert_type, severity, title, details,
            source_ip, link_name, acknowledged, whatsapp_sent, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?);
    """, (aid, router_id, router_name, alert_type, severity, title, details, source_ip, link_name, now_iso))

    if send_whatsapp:
        _send_network_whatsapp_async(aid, router_name, ip_address, severity, title, details, source_ip)
    return aid


def _row_to_router_cfg(r):
    return {
        "id": r["id"],
        "name": r["name"],
        "clientId": r["client_id"] or "",
        "ipAddress": r["ip_address"],
        "protocol": r["protocol"] or "rest_http",
        "port": int(r["port"] or 80),
        "winboxPort": int(r["winbox_port"] or 8291),
        "webfigUrl": r["webfig_url"] or "",
        "username": r["username"] or "admin",
        "password": r["password"] or "",
        "wanLinks": json.loads(r["wan_links_json"] or "[]"),
        "checkIntervalSec": int(r["check_interval_sec"] or 60),
        "alertWhatsapp": bool(r["alert_whatsapp"]),
        "enabled": bool(r["enabled"]),
        "isOnline": bool(r["is_online"]),
        "internetStatus": r["internet_status"] or "unknown",
        "securityStatus": r["security_status"] or "unknown",
        "identity": r["identity"] or "",
        "routerosVersion": r["routeros_version"] or "",
        "boardName": r["board_name"] or "",
        "firewallDropsTotal": int(r["firewall_drops_total"] or 0),
        "lastTelemetry": json.loads(r["last_telemetry_json"] or "{}")
    }


def evaluate_and_save_router_check(router_id):
    """Coleta telemetria real de um MikroTik, detecta quedas de link/ataques, persiste e alerta."""
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT * FROM mikrotik_routers WHERE id = ?;", (router_id,))
    row = cur.fetchone()
    conn.close()
    if not row:
        return None

    cfg = _row_to_router_cfg(row)
    prev_online = bool(row["is_online"])
    prev_checked = row["last_checked_at"]
    prev_links = {l.get("id") or l.get("name"): l for l in cfg["wanLinks"]}

    # Coleta fora do lock do SQLite para não travar outras requisições
    tel = mikrotik_monitor.collect_router_telemetry(cfg, prev_telemetry=cfg.get("lastTelemetry"))

    with _NETWORK_CHECK_LOCK:
        conn = get_conn()
        cur = conn.cursor()
        try:
            cur.execute("SELECT * FROM mikrotik_routers WHERE id = ?;", (router_id,))
            if not cur.fetchone():
                return tel

            send_wa = bool(cfg["alertWhatsapp"])
            r_name = cfg["name"]
            r_ip = cfg["ipAddress"]

            # 1. Detecta transição Online <-> Offline do Roteador
            if prev_checked is not None:
                if prev_online and not tel["isOnline"]:
                    create_network_alert(
                        cur, router_id, r_name, r_ip,
                        "ROUTER_OFFLINE", "critical",
                        f"MikroTik {r_name} ficou OFFLINE / Sem Comunicação!",
                        tel.get("lastError") or "O roteador deixou de responder às verificações. Possível queda total de energia ou internet.",
                        send_whatsapp=send_wa
                    )
                elif (not prev_online) and tel["isOnline"]:
                    create_network_alert(
                        cur, router_id, r_name, r_ip,
                        "ROUTER_ONLINE", "resolved",
                        f"MikroTik {r_name} voltou ONLINE!",
                        f"Comunicação restabelecida com latência de {tel.get('lastLatencyMs') or 0}ms.",
                        send_whatsapp=send_wa
                    )

            # 2. Detecta queda ou retorno individual de cada Link WAN (Link 1, Link 2, etc.)
            new_links = tel.get("wanLinks") or []
            online_other_names = [l["name"] for l in new_links if l.get("status") == "online"]
            for lnk in new_links:
                l_key = lnk.get("id") or lnk.get("name")
                prev_l = prev_links.get(l_key)
                prev_st = prev_l.get("status", "unknown") if prev_l else "unknown"
                curr_st = lnk.get("status", "unknown")

                if prev_st == "online" and curr_st == "offline" and tel["isOnline"]:
                    backup_info = (
                        f" Failover ativo via: {', '.join(online_other_names)}."
                        if online_other_names
                        else " ATENÇÃO: Nenhum outro link ativo — CLIENTE SEM INTERNET!"
                    )
                    create_network_alert(
                        cur, router_id, r_name, r_ip,
                        "LINK_DOWN", "critical",
                        f"Queda de Link: {lnk['name']} ({lnk.get('interface') or 'WAN'}) CAIU!",
                        f"{lnk.get('lastError') or 'Link sem conectividade'}.{backup_info}",
                        link_name=lnk["name"],
                        send_whatsapp=send_wa
                    )
                elif prev_st == "offline" and curr_st == "online":
                    create_network_alert(
                        cur, router_id, r_name, r_ip,
                        "LINK_UP", "resolved",
                        f"Link Restabelecido: {lnk['name']} voltou ONLINE!",
                        f"Interface {lnk.get('interface') or 'WAN'} normalizada (latência {lnk.get('latencyMs') or '-'}ms).",
                        link_name=lnk["name"],
                        send_whatsapp=send_wa
                    )

            # 3. Detecta Ataques & Ameaças de Segurança (com cooldown de 10 minutos por tipo)
            sec = tel.get("security") or {}
            for threat in (sec.get("threats") or []):
                create_network_alert(
                    cur, router_id, r_name, r_ip,
                    threat.get("type", "ATTACK_FIREWALL"),
                    threat.get("severity", "warning"),
                    threat.get("title", "Atividade suspeita no MikroTik"),
                    threat.get("details", ""),
                    source_ip=threat.get("sourceIp", ""),
                    send_whatsapp=(send_wa and threat.get("severity") == "critical"),
                    cooldown_sec=600
                )

            telemetry_snapshot = {
                "checkedAt": tel["checkedAt"],
                "interfaces": (tel.get("interfaces") or [])[:60],
                "security": sec
            }

            cur.execute("""
                UPDATE mikrotik_routers SET
                    wan_links_json = ?,
                    is_online = ?,
                    internet_status = ?,
                    security_status = ?,
                    routeros_version = ?,
                    board_name = ?,
                    identity = ?,
                    uptime = ?,
                    cpu_load = ?,
                    memory_percent = ?,
                    active_connections = ?,
                    firewall_drops_total = ?,
                    firewall_drops_delta = ?,
                    blacklist_count = ?,
                    brute_force_count = ?,
                    last_latency_ms = ?,
                    last_error = ?,
                    last_telemetry_json = ?,
                    last_checked_at = ?
                WHERE id = ?;
            """, (
                json.dumps(new_links, ensure_ascii=False),
                1 if tel["isOnline"] else 0,
                tel["internetStatus"],
                tel["securityStatus"],
                tel["routerosVersion"],
                tel["boardName"],
                tel["identity"],
                tel["uptime"],
                int(tel["cpuLoad"] or 0),
                float(tel["memoryPercent"] or 0),
                int(tel["activeConnections"] or 0),
                int(tel["firewallDropsTotal"] or 0),
                int(tel["firewallDropsDelta"] or 0),
                int(tel["blacklistCount"] or 0),
                int(tel["bruteForceCount"] or 0),
                tel["lastLatencyMs"],
                tel["lastError"],
                json.dumps(telemetry_snapshot, ensure_ascii=False),
                tel["checkedAt"],
                router_id
            ))
            conn.commit()
        finally:
            conn.close()

    return tel


def network_monitor_daemon_loop():
    """Thread em segundo plano que monitora continuamente os MikroTiks cadastrados."""
    time.sleep(5)
    while True:
        try:
            conn = get_conn()
            cur = conn.cursor()
            cur.execute("SELECT id, check_interval_sec, last_checked_at FROM mikrotik_routers WHERE enabled = 1;")
            rows = cur.fetchall()
            conn.close()

            now_utc = datetime.now(timezone.utc)
            for r in rows:
                interval = max(15, int(r["check_interval_sec"] or 60))
                last_str = r["last_checked_at"]
                should_check = True
                if last_str:
                    try:
                        last_dt = datetime.fromisoformat(last_str.replace("Z", "+00:00"))
                        if (now_utc - last_dt).total_seconds() < interval:
                            should_check = False
                    except Exception:
                        should_check = True
                if should_check:
                    try:
                        evaluate_and_save_router_check(r["id"])
                    except Exception as exc:
                        print(f"[NetMon] Erro verificando roteador {r['id']}: {exc}")
        except Exception as exc:
            print(f"[NetMon] Erro no loop daemon: {exc}")
        time.sleep(15)


class AppRequestHandler(SimpleHTTPRequestHandler):
    def end_headers(self):
        # Impede cache obsoleto de app.js, db.js, styles.css e index.html no navegador após atualizações
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        super().end_headers()

    def log_message(self, fmt, *args):
        # Evita poluir o log com o polling em tempo real de /api/state
        if self.command == "GET" and self.path.startswith("/api/state"):
            return
        super().log_message(fmt, *args)

    def _send_json(self, data, status=200):
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", 0))
        if length == 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        return json.loads(raw)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/state":
            self._send_json(fetch_full_state())
            return
        return super().do_GET()

    def do_POST(self):
        parsed = urlparse(self.path)
        body = self._read_json()
        conn = get_conn()
        cur = conn.cursor()

        try:
            # 1. LOGIN (Admin, Técnico ou Usuário Comum — Aceita Login/E-mail ou Nome)
            if parsed.path == "/api/auth/login":
                identifier = (body.get("identifier") or "").strip()
                password = (body.get("password") or "").strip()

                cur.execute("SELECT * FROM contract WHERE id = 1;")
                c_row = cur.fetchone()
                admin_user_cfg = (c_row["admin_user"] or "admin").strip().lower()
                admin_pass_cfg = (c_row["admin_password"] or "admin123").strip()

                if identifier.lower() in (admin_user_cfg, "admin", "admin@admin.com") and password in (admin_pass_cfg, "admin123"):
                    self._send_json({
                        "ok": True,
                        "session": {
                            "role": "ADMIN",
                            "name": "Administrador Geral",
                            "email": c_row["admin_user"] or "admin",
                            "department": "Diretoria / Gestão TI",
                            "userId": None,
                            "clientId": "",
                            "mustChangePassword": False,
                            "avatar": c_row["admin_avatar"] or "",
                            "themeColor": c_row["theme_color"] or "indigo"
                        }
                    })
                    return

                cur.execute(
                    "SELECT * FROM users WHERE (LOWER(email) = LOWER(?) OR LOWER(name) = LOWER(?)) AND password = ?;",
                    (identifier, identifier, password)
                )
                u_row = cur.fetchone()
                if u_row:
                    if bool(u_row["is_blocked"]):
                        self._send_json({
                            "ok": False,
                            "error": "Acesso bloqueado pelo Administrador. Entre em contato com a gestão do contrato."
                        }, 403)
                        return

                    user_access_role = u_row["access_role"] if u_row["access_role"] in ("ADMIN", "TECH", "USER") else "USER"
                    must_change = bool(u_row["must_change_password"]) if "must_change_password" in u_row.keys() and u_row["must_change_password"] is not None else True
                    self._send_json({
                        "ok": True,
                        "session": {
                            "role": user_access_role,
                            "userId": u_row["id"],
                            "clientId": (u_row["client_id"] if "client_id" in u_row.keys() else "") or "",
                            "name": u_row["name"],
                            "email": u_row["email"],
                            "phone": u_row["phone"] or "",
                            "department": u_row["department"],
                            "jobRole": u_row["role"],
                            "isVip": bool(u_row["is_vip"]),
                            "mustChangePassword": must_change,
                            "avatar": u_row["avatar"] or "",
                            "themeColor": u_row["theme_color"] or c_row["theme_color"] or "indigo"
                        }
                    })
                    return

                self._send_json({"ok": False, "error": "Credenciais inválidas. Verifique seu login/e-mail e senha."}, 401)
                return

            # 1B. RESETAR TODAS AS SENHAS (ADMIN -> admin123, USUÁRIOS -> 123456 + DESBLOQUEAR)
            if parsed.path == "/api/auth/reset-passwords":
                cur.execute("UPDATE contract SET admin_user = 'admin', admin_password = 'admin123' WHERE id = 1;")
                cur.execute("UPDATE users SET password = '123456', is_blocked = 0, must_change_password = 1;")
                conn.commit()
                self._send_json({"ok": True, "state": fetch_full_state()})
                return

            # 2. ATUALIZAR CONTRATO PADRÃO E IDENTIDADE VISUAL (LOGO DA EMPRESA E HORÁRIO DE EXPEDIENTE)
            if parsed.path == "/api/contract":
                cur.execute("SELECT * FROM contract WHERE id = 1;")
                curr = cur.fetchone()
                cur.execute("""
                    UPDATE contract SET
                        client_name = ?,
                        cnpj = ?,
                        contract_number = ?,
                        monthly_hours_quota = ?,
                        sla_target_percent = ?,
                        manager_name = ?,
                        company_name = ?,
                        company_logo = ?,
                        login_subtitle = ?,
                        support_contact = ?,
                        admin_avatar = ?,
                        theme_color = ?,
                        business_hours_start = ?,
                        business_hours_end = ?,
                        business_days = ?,
                        lunch_break_enabled = ?,
                        lunch_start = ?,
                        lunch_end = ?,
                        admin_phone = ?,
                        whatsapp_enabled = ?,
                        whatsapp_api_url = ?,
                        whatsapp_api_key = ?,
                        whatsapp_instance = ?,
                        whatsapp_notify_tech = ?,
                        whatsapp_notify_user = ?,
                        whatsapp_notify_admin = ?
                    WHERE id = 1;
                """, (
                    body.get("clientName", curr["client_name"]),
                    body.get("cnpj", curr["cnpj"]),
                    body.get("contractNumber", curr["contract_number"]),
                    float(body.get("monthlyHoursQuota", curr["monthly_hours_quota"]) or 0),
                    float(body.get("slaTargetPercent", curr["sla_target_percent"]) or 95),
                    body.get("managerName", curr["manager_name"]),
                    body.get("companyName", curr["company_name"] or "ServiceDesk Pro"),
                    body.get("companyLogo", curr["company_logo"] or ""),
                    body.get("loginSubtitle", curr["login_subtitle"] or "Portal de Chamados Técnicos & Controle de SLA"),
                    body.get("supportContact", curr["support_contact"] or ""),
                    body.get("adminAvatar", curr["admin_avatar"] or ""),
                    body.get("themeColor", curr["theme_color"] or "indigo"),
                    (body.get("businessHoursStart") if "businessHoursStart" in body else (curr["business_hours_start"] if "business_hours_start" in curr.keys() else "08:00")) or "08:00",
                    (body.get("businessHoursEnd") if "businessHoursEnd" in body else (curr["business_hours_end"] if "business_hours_end" in curr.keys() else "18:00")) or "18:00",
                    (body.get("businessDays") if "businessDays" in body else (curr["business_days"] if "business_days" in curr.keys() else "1,2,3,4,5")) or "1,2,3,4,5",
                    1 if (body.get("lunchBreakEnabled", True) in (True, 1, "1", "true")) else 0,
                    (body.get("lunchStart") if "lunchStart" in body else (curr["lunch_start"] if "lunch_start" in curr.keys() else "12:00")) or "12:00",
                    (body.get("lunchEnd") if "lunchEnd" in body else (curr["lunch_end"] if "lunch_end" in curr.keys() else "13:00")) or "13:00",
                    (body.get("adminPhone") if "adminPhone" in body else (curr["admin_phone"] if "admin_phone" in curr.keys() else "")) or "",
                    1 if (body.get("whatsappEnabled", False) in (True, 1, "1", "true")) else 0,
                    (body.get("whatsappApiUrl") if "whatsappApiUrl" in body else (curr["whatsapp_api_url"] if "whatsapp_api_url" in curr.keys() else "")) or "",
                    (body.get("whatsappApiKey") if "whatsappApiKey" in body else (curr["whatsapp_api_key"] if "whatsapp_api_key" in curr.keys() else "")) or "",
                    (body.get("whatsappInstance") if "whatsappInstance" in body else (curr["whatsapp_instance"] if "whatsapp_instance" in curr.keys() else "")) or "",
                    1 if (body.get("whatsappNotifyTech", True) in (True, 1, "1", "true")) else 0,
                    1 if (body.get("whatsappNotifyUser", True) in (True, 1, "1", "true")) else 0,
                    1 if (body.get("whatsappNotifyAdmin", True) in (True, 1, "1", "true")) else 0
                ))
                if body.get("adminPassword"):
                    cur.execute("UPDATE contract SET admin_password = ? WHERE id = 1;", (body["adminPassword"],))
                conn.commit()
                self._send_json({"ok": True, "state": fetch_full_state()})
                return

            # 2A. TESTAR DISPARO DE MENSAGEM WHATSAPP
            if parsed.path == "/api/whatsapp/test":
                cur.execute("SELECT * FROM contract WHERE id = 1;")
                contract_row = cur.fetchone()
                
                target_phone = (body.get("phone") or (contract_row["admin_phone"] if contract_row and "admin_phone" in contract_row.keys() else "") or "").strip()
                api_url = (body.get("apiUrl") or (contract_row["whatsapp_api_url"] if contract_row and "whatsapp_api_url" in contract_row.keys() else "") or "").strip()
                api_key = (body.get("apiKey") or (contract_row["whatsapp_api_key"] if contract_row and "whatsapp_api_key" in contract_row.keys() else "") or "").strip()
                instance = (body.get("instance") or (contract_row["whatsapp_instance"] if contract_row and "whatsapp_instance" in contract_row.keys() else "") or "").strip()
                
                if not target_phone:
                    self._send_json({"ok": False, "error": "Informe o número de WhatsApp de destino (com DDD)."}, status=400)
                    return
                if not api_url:
                    self._send_json({"ok": False, "error": "Informe a URL da API do WhatsApp."}, status=400)
                    return
                
                test_msg = (
                    "🔔 *ServiceDesk Pro - Teste de Notificação*\n\n"
                    "Olá! Este é um disparo de teste do seu sistema de chamados técnicos.\n"
                    "A integração com o WhatsApp está operando normalmente! ✅\n\n"
                    f"⏰ Disparado em: {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}"
                )
                
                ok, status_msg = send_whatsapp_raw(api_url, api_key, instance, target_phone, test_msg)
                if ok:
                    self._send_json({"ok": True, "message": f"Mensagem enviada com sucesso para {target_phone} ({status_msg})!"})
                else:
                    self._send_json({"ok": False, "error": f"Erro no envio para {target_phone}: {status_msg}"}, status=502)
                return

            # 2B. CADASTRAR NOVO CLIENTE DE CONTRATO FIXO (MÚLTIPLOS CLIENTES)
            if parsed.path == "/api/clients":
                cid = "cli-" + str(int(time.time() * 1000))
                now_iso = datetime.now(timezone.utc).isoformat()
                cur.execute("""
                    INSERT INTO clients (
                        id, name, cnpj, contract_number, plan_type,
                        monthly_hours_quota, sla_target_percent, manager_name, phone, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """, (
                    cid,
                    body["name"].strip(),
                    (body.get("cnpj") or "").strip(),
                    (body.get("contractNumber") or "").strip(),
                    (body.get("planType") or "Contrato Fixo Mensal").strip(),
                    float(body.get("monthlyHoursQuota") or 40),
                    float(body.get("slaTargetPercent") or 95),
                    (body.get("managerName") or "").strip(),
                    (body.get("phone") or "").strip(),
                    body.get("status") or "Ativo",
                    now_iso
                ))
                conn.commit()
                self._send_json({"ok": True, "clientId": cid, "state": fetch_full_state()})
                return

            # 2C. EDITAR / ATUALIZAR CLIENTE DE CONTRATO FIXO
            if parsed.path == "/api/clients/update":
                cid = body.get("id")
                cur.execute("SELECT * FROM clients WHERE id = ?;", (cid,))
                c_row = cur.fetchone()
                if not c_row:
                    self._send_json({"ok": False, "error": "Cliente de contrato não encontrado."}, 404)
                    return

                cur.execute("""
                    UPDATE clients SET
                        name = ?,
                        cnpj = ?,
                        contract_number = ?,
                        plan_type = ?,
                        monthly_hours_quota = ?,
                        sla_target_percent = ?,
                        manager_name = ?,
                        phone = ?,
                        status = ?
                    WHERE id = ?;
                """, (
                    (body.get("name") or c_row["name"]).strip(),
                    (body.get("cnpj") if "cnpj" in body else (c_row["cnpj"] or "")).strip(),
                    (body.get("contractNumber") if "contractNumber" in body else (c_row["contract_number"] or "")).strip(),
                    (body.get("planType") or c_row["plan_type"] or "Contrato Fixo Mensal").strip(),
                    float(body.get("monthlyHoursQuota") if "monthlyHoursQuota" in body and body["monthlyHoursQuota"] is not None else c_row["monthly_hours_quota"]),
                    float(body.get("slaTargetPercent") if "slaTargetPercent" in body and body["slaTargetPercent"] is not None else c_row["sla_target_percent"]),
                    (body.get("managerName") if "managerName" in body else (c_row["manager_name"] or "")).strip(),
                    (body.get("phone") if "phone" in body else (c_row["phone"] or "")).strip(),
                    body.get("status") or c_row["status"] or "Ativo",
                    cid
                ))
                conn.commit()
                self._send_json({"ok": True, "state": fetch_full_state()})
                return

            # 3. CADASTRAR USUÁRIO (ADMIN, TÉCNICO OU USUÁRIO COMUM + CLIENTE VINCULADO + TROCA SENHA 1º ACESSO)
            if parsed.path == "/api/users":
                uid = "usr-" + str(int(time.time() * 1000))
                now_iso = datetime.now(timezone.utc).isoformat()
                access_role = body.get("accessRole", "USER")
                if access_role not in ("ADMIN", "TECH", "USER"):
                    access_role = "USER"

                must_change = 1 if body.get("mustChangePassword", True) else 0

                cur.execute("""
                    INSERT INTO users (
                        id, name, email, password, phone, department, role,
                        access_role, client_id, is_vip, is_blocked, must_change_password, avatar, theme_color, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """, (
                    uid,
                    body["name"].strip(),
                    body["email"].strip().lower(),
                    (body.get("password") or "123456").strip(),
                    (body.get("phone") or "").strip(),
                    body["department"].strip(),
                    (body.get("role") or "").strip(),
                    access_role,
                    (body.get("clientId") or "").strip(),
                    1 if body.get("isVip") else 0,
                    1 if body.get("isBlocked") else 0,
                    must_change,
                    body.get("avatar") or "",
                    body.get("themeColor") or "indigo",
                    now_iso
                ))
                conn.commit()
                self._send_json({"ok": True, "userId": uid, "state": fetch_full_state()})
                return

            # 3B. ATUALIZAR / GERENCIAR USUÁRIO PELO ADMIN (EDIÇÃO, BLOQUEIO, DESBLOQUEIO DE SENHA, CLIENTE)
            if parsed.path == "/api/users/update":
                uid = body.get("id")
                cur.execute("SELECT * FROM users WHERE id = ?;", (uid,))
                u_row = cur.fetchone()
                if not u_row:
                    self._send_json({"ok": False, "error": "Usuário não encontrado."}, 404)
                    return

                access_role = body.get("accessRole", u_row["access_role"] or "USER")
                if access_role not in ("ADMIN", "TECH", "USER"):
                    access_role = "USER"

                new_pass = (body.get("password") or "").strip() or u_row["password"]
                is_vip = 1 if body.get("isVip", bool(u_row["is_vip"])) else 0
                is_blocked = 1 if body.get("isBlocked", bool(u_row["is_blocked"])) else 0

                curr_must_change = bool(u_row["must_change_password"]) if "must_change_password" in u_row.keys() and u_row["must_change_password"] is not None else True
                must_change = 1 if body.get("mustChangePassword", curr_must_change) else 0

                cur.execute("""
                    UPDATE users SET
                        name = ?,
                        email = ?,
                        password = ?,
                        phone = ?,
                        department = ?,
                        role = ?,
                        access_role = ?,
                        client_id = ?,
                        is_vip = ?,
                        is_blocked = ?,
                        must_change_password = ?,
                        avatar = ?,
                        theme_color = ?
                    WHERE id = ?;
                """, (
                    (body.get("name") or u_row["name"]).strip(),
                    (body.get("email") or u_row["email"]).strip().lower(),
                    new_pass,
                    (body.get("phone") if "phone" in body else (u_row["phone"] or "")).strip(),
                    (body.get("department") or u_row["department"]).strip(),
                    (body.get("role") if "role" in body else (u_row["role"] or "")).strip(),
                    access_role,
                    (body.get("clientId") if "clientId" in body else (u_row["client_id"] or "")).strip(),
                    is_vip,
                    is_blocked,
                    must_change,
                    body.get("avatar", u_row["avatar"] or ""),
                    body.get("themeColor", u_row["theme_color"] or "indigo"),
                    uid
                ))
                conn.commit()
                self._send_json({"ok": True, "state": fetch_full_state()})
                return

            # 3C. ATUALIZAR MEU PERFIL & CONFIGURAÇÕES (COR DO TEMA, FOTO DE PERFIL, TROCA DE SENHA)
            if parsed.path == "/api/profile/update":
                user_id = body.get("userId")
                current_password = (body.get("currentPassword") or "").strip()
                new_password = (body.get("newPassword") or "").strip()
                theme_color = body.get("themeColor")
                avatar = body.get("avatar")
                name = body.get("name")
                phone = body.get("phone")

                # Caso seja o Administrador Mestre (sem userId na tabela users)
                if not user_id:
                    cur.execute("SELECT * FROM contract WHERE id = 1;")
                    c_row = cur.fetchone()
                    if new_password:
                        if current_password and current_password != c_row["admin_password"]:
                            self._send_json({"ok": False, "error": "A senha atual do Administrador está incorreta."}, 400)
                            return
                        cur.execute("UPDATE contract SET admin_password = ? WHERE id = 1;", (new_password,))
                    if avatar is not None:
                        cur.execute("UPDATE contract SET admin_avatar = ? WHERE id = 1;", (avatar,))
                    if theme_color:
                        cur.execute("UPDATE contract SET theme_color = ? WHERE id = 1;", (theme_color,))
                    conn.commit()
                    self._send_json({"ok": True, "state": fetch_full_state()})
                    return

                # Usuário cadastrado na tabela users (Admin cadastrado, Técnico ou Usuário Comum)
                cur.execute("SELECT * FROM users WHERE id = ?;", (user_id,))
                u_row = cur.fetchone()
                if not u_row:
                    self._send_json({"ok": False, "error": "Perfil de usuário não encontrado."}, 404)
                    return

                if new_password:
                    if current_password and current_password != u_row["password"]:
                        self._send_json({"ok": False, "error": "Sua senha atual está incorreta."}, 400)
                        return
                    cur.execute(
                        "UPDATE users SET password = ?, must_change_password = 0 WHERE id = ?;",
                        (new_password, user_id)
                    )

                if avatar is not None:
                    cur.execute("UPDATE users SET avatar = ? WHERE id = ?;", (avatar, user_id))
                if theme_color:
                    cur.execute("UPDATE users SET theme_color = ? WHERE id = ?;", (theme_color, user_id))
                if name:
                    cur.execute("UPDATE users SET name = ? WHERE id = ?;", (name.strip(), user_id))
                if phone is not None:
                    cur.execute("UPDATE users SET phone = ? WHERE id = ?;", (phone.strip(), user_id))

                conn.commit()
                self._send_json({"ok": True, "state": fetch_full_state()})
                return

            # 4. CADASTRAR TIPO DE PROBLEMA & SLA (SLA DE RESOLUÇÃO + SLA DE PRIMEIRA RESPOSTA)
            if parsed.path == "/api/problems":
                pid = "prb-" + str(int(time.time() * 1000))
                cur.execute("""
                    INSERT INTO problem_types (id, name, category, default_sla_hours, first_response_sla_hours, priority, description)
                    VALUES (?, ?, ?, ?, ?, ?, ?);
                """, (
                    pid,
                    body["name"].strip(),
                    body["category"].strip(),
                    float(body.get("defaultSlaHours") or 4),
                    float(body.get("firstResponseSlaHours") or 1),
                    body.get("priority", "Média"),
                    (body.get("description") or "").strip()
                ))
                conn.commit()
                self._send_json({"ok": True, "problemId": pid, "state": fetch_full_state()})
                return

            # 4B. CADASTRAR / VINCULAR EQUIPAMENTO NO INVENTÁRIO (COM DEDUPLICAÇÃO POR NÚMERO DE SÉRIE)
            if parsed.path == "/api/equipment":
                name = (body.get("name") or "").strip()
                eq_type = (body.get("type") or "Desktop").strip()
                serial = (body.get("serialNumber") or "").strip().upper()
                client_id = (body.get("clientId") or "").strip()
                user_id = (body.get("userId") or "").strip()
                notes = (body.get("notes") or "").strip()
                now_iso = datetime.now(timezone.utc).isoformat()

                if not serial:
                    self._send_json({"ok": False, "error": "Número de série do equipamento é obrigatório."}, 400)
                    return

                # Deduplicação: verifica se já existe equipamento cadastrado com o mesmo número de série
                cur.execute("SELECT * FROM equipment WHERE UPPER(serial_number) = ?;", (serial,))
                existing = cur.fetchone()

                if existing:
                    # Já existe no inventário: atualiza dados complementares e reutiliza o mesmo ID para evitar duplicidade
                    eq_id = existing["id"]
                    cur.execute("""
                        UPDATE equipment SET
                            name = CASE WHEN ? != '' THEN ? ELSE name END,
                            type = CASE WHEN ? != '' THEN ? ELSE type END,
                            client_id = CASE WHEN ? != '' THEN ? ELSE client_id END,
                            user_id = CASE WHEN ? != '' THEN ? ELSE user_id END,
                            notes = CASE WHEN ? != '' THEN ? ELSE notes END
                        WHERE id = ?;
                    """, (name, name, eq_type, eq_type, client_id, client_id, user_id, user_id, notes, notes, eq_id))
                    conn.commit()
                    self._send_json({"ok": True, "equipmentId": eq_id, "reused": True, "state": fetch_full_state()})
                    return

                # Novo equipamento
                eq_id = "eq-" + str(int(time.time() * 1000))
                cur.execute("""
                    INSERT INTO equipment (id, name, type, serial_number, client_id, user_id, notes, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """, (eq_id, name or f"Equipamento {eq_type}", eq_type, serial, client_id, user_id, notes, now_iso))
                conn.commit()
                self._send_json({"ok": True, "equipmentId": eq_id, "reused": False, "state": fetch_full_state()})
                return

            # 4C. ATUALIZAR / EDITAR EQUIPAMENTO NO INVENTÁRIO
            if parsed.path == "/api/equipment/update":
                eq_id = body.get("id")
                cur.execute("SELECT * FROM equipment WHERE id = ?;", (eq_id,))
                eq_row = cur.fetchone()
                if not eq_row:
                    self._send_json({"ok": False, "error": "Equipamento não encontrado."}, 404)
                    return

                new_serial = (body.get("serialNumber") or eq_row["serial_number"]).strip().upper()
                cur.execute("""
                    UPDATE equipment SET
                        name = ?,
                        type = ?,
                        serial_number = ?,
                        client_id = ?,
                        user_id = ?,
                        notes = ?
                    WHERE id = ?;
                """, (
                    (body.get("name") or eq_row["name"]).strip(),
                    (body.get("type") or eq_row["type"]).strip(),
                    new_serial,
                    (body.get("clientId") if "clientId" in body else (eq_row["client_id"] or "")).strip(),
                    (body.get("userId") if "userId" in body else (eq_row["user_id"] or "")).strip(),
                    (body.get("notes") if "notes" in body else (eq_row["notes"] or "")).strip(),
                    eq_id
                ))
                conn.commit()
                self._send_json({"ok": True, "state": fetch_full_state()})
                return

            # 5. ABRIR NOVO CHAMADO (COM EQUIPAMENTO + SLA EM DIAS E HORAS ÚTEIS DE EXPEDIENTE)
            if parsed.path == "/api/tickets":
                cur.execute("SELECT COUNT(*) as cnt FROM tickets;")
                next_num = 1001 + cur.fetchone()["cnt"]
                tid = f"CH-{next_num}"
                now = datetime.now(timezone.utc)

                # Busca expediente configurado no contrato
                cur.execute("SELECT business_hours_start, business_hours_end, business_days, lunch_break_enabled, lunch_start, lunch_end FROM contract WHERE id = 1;")
                cfg_row = cur.fetchone()
                bh_start = (cfg_row["business_hours_start"] if cfg_row and "business_hours_start" in cfg_row.keys() else "08:00") or "08:00"
                bh_end = (cfg_row["business_hours_end"] if cfg_row and "business_hours_end" in cfg_row.keys() else "18:00") or "18:00"
                bh_days = (cfg_row["business_days"] if cfg_row and "business_days" in cfg_row.keys() else "1,2,3,4,5") or "1,2,3,4,5"
                bh_lunch_enabled = bool(cfg_row["lunch_break_enabled"]) if cfg_row and "lunch_break_enabled" in cfg_row.keys() and cfg_row["lunch_break_enabled"] is not None else True
                bh_lunch_start = (cfg_row["lunch_start"] if cfg_row and "lunch_start" in cfg_row.keys() else "12:00") or "12:00"
                bh_lunch_end = (cfg_row["lunch_end"] if cfg_row and "lunch_end" in cfg_row.keys() else "13:00") or "13:00"

                # Se clientId não veio no body, herda do usuário solicitante
                client_id = (body.get("clientId") or "").strip()
                if not client_id and body.get("userId"):
                    cur.execute("SELECT client_id FROM users WHERE id = ?;", (body["userId"],))
                    ur = cur.fetchone()
                    if ur and ur["client_id"]:
                        client_id = ur["client_id"]

                # Tratamento de Equipamento: Se veio um novo equipamento no corpo do chamado, cadastra ou deduplica
                equipment_id = (body.get("equipmentId") or "").strip()
                new_equip_obj = body.get("newEquipment")
                if isinstance(new_equip_obj, dict) and new_equip_obj.get("serialNumber"):
                    eq_serial = new_equip_obj.get("serialNumber", "").strip().upper()
                    cur.execute("SELECT id FROM equipment WHERE UPPER(serial_number) = ?;", (eq_serial,))
                    eq_found = cur.fetchone()
                    if eq_found:
                        equipment_id = eq_found["id"]
                    else:
                        equipment_id = "eq-" + str(int(time.time() * 1000))
                        eq_name = new_equip_obj.get("name", "").strip() or f"Equipamento {new_equip_obj.get('type', 'Desktop')}"
                        cur.execute("""
                            INSERT INTO equipment (id, name, type, serial_number, client_id, user_id, notes, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                        """, (
                            equipment_id,
                            eq_name,
                            new_equip_obj.get("type", "Desktop"),
                            eq_serial,
                            client_id,
                            body.get("userId") or "",
                            new_equip_obj.get("notes", "") or "Cadastrado via chamado " + tid,
                            now.isoformat()
                        ))

                # Prazos SLA calculados em horas úteis de expediente
                sla_hours = float(body.get("slaHours") or 4)
                first_resp_sla = float(body.get("firstResponseSlaHours") or 1.0)
                if not body.get("firstResponseSlaHours") and body.get("problemTypeId"):
                    cur.execute("SELECT first_response_sla_hours FROM problem_types WHERE id = ?;", (body["problemTypeId"],))
                    prb_row = cur.fetchone()
                    if prb_row and "first_response_sla_hours" in prb_row.keys() and prb_row["first_response_sla_hours"]:
                        first_resp_sla = float(prb_row["first_response_sla_hours"])

                due_dt_str = body.get("dueAt")
                first_resp_due_str = body.get("firstResponseDueAt")

                if not due_dt_str:
                    due_dt = calculate_business_due(now, sla_hours, bh_start, bh_end, bh_days, bh_lunch_enabled, bh_lunch_start, bh_lunch_end)
                    due_dt_str = due_dt.isoformat()

                if not first_resp_due_str:
                    first_resp_due_dt = calculate_business_due(now, first_resp_sla, bh_start, bh_end, bh_days, bh_lunch_enabled, bh_lunch_start, bh_lunch_end)
                    first_resp_due_str = first_resp_due_dt.isoformat()

                tech_val = (body.get("technician") or "Aguardando Direcionamento (Admin)").strip()
                is_assigned = tech_val.lower() not in ("", "aguardando direcionamento (admin)", "aguardando atribuição", "não atribuído")
                assigned_at = now.isoformat() if is_assigned else None
                started_at = None
                first_responded_at = None

                cur.execute("""
                    INSERT INTO tickets (
                        id, title, description, user_id, client_id, equipment_id, problem_type_id,
                        sla_hours, first_response_sla_hours, priority, status, technician, hours_spent,
                        created_at, assigned_at, started_at, first_response_due_at, first_responded_at, due_at, resolved_at, notes_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Aberto', ?, 0, ?, ?, ?, ?, ?, ?, NULL, '[]');
                """, (
                    tid,
                    body["title"].strip(),
                    body["description"].strip(),
                    body["userId"],
                    client_id,
                    equipment_id,
                    body["problemTypeId"],
                    sla_hours,
                    first_resp_sla,
                    body.get("priority", "Média"),
                    tech_val,
                    now.isoformat(),
                    assigned_at,
                    started_at,
                    first_resp_due_str,
                    first_responded_at,
                    due_dt_str
                ))
                conn.commit()

                # Disparo automático via WhatsApp
                trigger_whatsapp_event_async("NEW_TICKET", {
                    "id": tid,
                    "title": body["title"].strip(),
                    "userId": body["userId"],
                    "priority": body.get("priority", "Média"),
                    "technician": tech_val,
                    "status": "Aberto"
                })

                self._send_json({"ok": True, "ticketId": tid, "state": fetch_full_state()})
                return

            # 6. ATUALIZAR / EDITAR / FINALIZAR CHAMADO (STATUS, TÉCNICO, HORAS, PROBLEMA ENCONTRADO, SERVIÇO REALIZADO + BANCO DE SOLUÇÕES)
            if parsed.path == "/api/tickets/update":
                tid = body["id"]
                cur.execute("SELECT * FROM tickets WHERE id = ?;", (tid,))
                row = cur.fetchone()
                if not row:
                    self._send_json({"ok": False, "error": "Chamado não encontrado"}, 404)
                    return

                new_title = (body.get("title") or row["title"]).strip()
                new_desc = (body.get("description") or row["description"]).strip()
                new_user_id = body.get("userId") or row["user_id"]
                new_client_id = body.get("clientId") if "clientId" in body else (row["client_id"] or "")
                new_equip_id = body.get("equipmentId") if "equipmentId" in body else ((row["equipment_id"] if "equipment_id" in row.keys() else "") or "")
                new_prob_id = body.get("problemTypeId") or row["problem_type_id"]
                new_priority = body.get("priority") or row["priority"]
                new_sla_hours = float(body.get("slaHours") if "slaHours" in body and body["slaHours"] is not None else row["sla_hours"])

                # Busca configurações de expediente para recalcular vencimento em horas úteis
                cur.execute("SELECT business_hours_start, business_hours_end, business_days, lunch_break_enabled, lunch_start, lunch_end FROM contract WHERE id = 1;")
                cfg_row = cur.fetchone()
                bh_start = (cfg_row["business_hours_start"] if cfg_row and "business_hours_start" in cfg_row.keys() else "08:00") or "08:00"
                bh_end = (cfg_row["business_hours_end"] if cfg_row and "business_hours_end" in cfg_row.keys() else "18:00") or "18:00"
                bh_days = (cfg_row["business_days"] if cfg_row and "business_days" in cfg_row.keys() else "1,2,3,4,5") or "1,2,3,4,5"
                bh_lunch_enabled = bool(cfg_row["lunch_break_enabled"]) if cfg_row and "lunch_break_enabled" in cfg_row.keys() and cfg_row["lunch_break_enabled"] is not None else True
                bh_lunch_start = (cfg_row["lunch_start"] if cfg_row and "lunch_start" in cfg_row.keys() else "12:00") or "12:00"
                bh_lunch_end = (cfg_row["lunch_end"] if cfg_row and "lunch_end" in cfg_row.keys() else "13:00") or "13:00"

                # Recalcula o vencimento (due_at) caso o SLA em horas tenha sido editado pelo Admin
                due_at = row["due_at"]
                if abs(new_sla_hours - float(row["sla_hours"])) > 0.001:
                    try:
                        created_dt = datetime.fromisoformat(row["created_at"])
                        due_at = calculate_business_due(created_dt, new_sla_hours, bh_start, bh_end, bh_days, bh_lunch_enabled, bh_lunch_start, bh_lunch_end).isoformat()
                    except Exception:
                        pass

                new_status = body.get("status", row["status"])
                new_tech = body.get("technician", row["technician"])
                new_hours = float(body.get("hoursSpent", row["hours_spent"]))
                new_prob_found = (
                    body.get("problemFound").strip()
                    if "problemFound" in body and body.get("problemFound") is not None
                    else (row["problem_found"] if "problem_found" in row.keys() and row["problem_found"] else "")
                )
                new_serv_perf = (
                    body.get("servicePerformed").strip()
                    if "servicePerformed" in body and body.get("servicePerformed") is not None
                    else (row["service_performed"] if "service_performed" in row.keys() and row["service_performed"] else "")
                )

                # Controle de assigned_at (quando o chamado é direcionado para um técnico)
                curr_assigned_at = row["assigned_at"] if "assigned_at" in row.keys() else None
                if "assignedAt" in body:
                    assigned_at = body.get("assignedAt")
                elif new_tech != row["technician"] and (new_tech or "").lower().strip() not in ("", "aguardando direcionamento (admin)", "aguardando atribuição", "não atribuído"):
                    assigned_at = datetime.now(timezone.utc).isoformat()
                else:
                    assigned_at = curr_assigned_at

                # Controle de started_at (quando o técnico dá o aceite e inicia o atendimento)
                curr_started_at = row["started_at"] if "started_at" in row.keys() else None
                if "startedAt" in body:
                    started_at = body.get("startedAt")
                elif new_status == "Em Atendimento" and not curr_started_at:
                    started_at = datetime.now(timezone.utc).isoformat()
                elif new_status == "Aberto" and body.get("resetStartedAt"):
                    started_at = None
                else:
                    started_at = curr_started_at

                # Controle de first_responded_at (cumprimento do SLA de Primeira Resposta)
                curr_first_resp = row["first_responded_at"] if "first_responded_at" in row.keys() else None
                if "firstRespondedAt" in body:
                    first_responded_at = body.get("firstRespondedAt")
                elif (started_at or new_status == "Em Atendimento") and not curr_first_resp:
                    first_responded_at = started_at or datetime.now(timezone.utc).isoformat()
                else:
                    first_responded_at = curr_first_resp

                resolved_at = row["resolved_at"]
                if new_status == "Resolvido" and row["status"] != "Resolvido":
                    resolved_at = datetime.now(timezone.utc).isoformat()
                elif new_status != "Resolvido":
                    resolved_at = None

                cur.execute("""
                    UPDATE tickets SET
                        title = ?,
                        description = ?,
                        user_id = ?,
                        client_id = ?,
                        equipment_id = ?,
                        problem_type_id = ?,
                        sla_hours = ?,
                        priority = ?,
                        status = ?,
                        technician = ?,
                        hours_spent = ?,
                        problem_found = ?,
                        service_performed = ?,
                        assigned_at = ?,
                        started_at = ?,
                        first_responded_at = ?,
                        due_at = ?,
                        resolved_at = ?
                    WHERE id = ?;
                """, (
                    new_title,
                    new_desc,
                    new_user_id,
                    new_client_id,
                    new_equip_id,
                    new_prob_id,
                    new_sla_hours,
                    new_priority,
                    new_status,
                    new_tech,
                    new_hours,
                    new_prob_found,
                    new_serv_perf,
                    assigned_at,
                    started_at,
                    first_responded_at,
                    due_at,
                    resolved_at,
                    tid
                ))

                # Alimenta automaticamente o Banco de Soluções quando o chamado é finalizado com Problema Encontrado e/ou Serviço Realizado
                if new_status == "Resolvido" and (new_prob_found or new_serv_perf):
                    cur.execute("SELECT id, attachments_json FROM solutions WHERE ticket_id = ?;", (tid,))
                    existing_sol = cur.fetchone()
                    now_iso = resolved_at or datetime.now(timezone.utc).isoformat()
                    incoming_attachments = body.get("solutionAttachments") or []

                    if existing_sol:
                        current_atts = json.loads((existing_sol["attachments_json"] if "attachments_json" in existing_sol.keys() else "[]") or "[]")
                        if incoming_attachments:
                            existing_ids = {a.get("id") for a in current_atts if isinstance(a, dict)}
                            for att in incoming_attachments:
                                if isinstance(att, dict) and att.get("id") not in existing_ids:
                                    current_atts.append(att)
                        cur.execute("""
                            UPDATE solutions SET
                                problem_type_id = ?,
                                title = ?,
                                problem_found = ?,
                                service_performed = ?,
                                technician = ?,
                                hours_spent = ?,
                                attachments_json = ?,
                                created_at = ?
                            WHERE id = ?;
                        """, (
                            new_prob_id,
                            new_title,
                            new_prob_found or "Não especificado",
                            new_serv_perf or "Não especificado",
                            new_tech,
                            new_hours,
                            json.dumps(current_atts, ensure_ascii=False),
                            now_iso,
                            existing_sol["id"]
                        ))
                    else:
                        sol_id = "sol-" + str(int(time.time() * 1000))
                        cur.execute("""
                            INSERT INTO solutions (
                                id, ticket_id, problem_type_id, title, problem_found,
                                service_performed, technician, hours_spent, attachments_json, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                        """, (
                            sol_id,
                            tid,
                            new_prob_id,
                            new_title,
                            new_prob_found or "Não especificado",
                            new_serv_perf or "Não especificado",
                            new_tech,
                            new_hours,
                            json.dumps(incoming_attachments, ensure_ascii=False),
                            now_iso
                        ))

                conn.commit()

                # Notificações automáticas via WhatsApp (Direcionamento, Aceite e Resolução)
                if new_tech != row["technician"] and (new_tech or "").lower().strip() not in ("", "aguardando direcionamento (admin)", "aguardando atribuição", "não atribuído", "fila técnica geral"):
                    trigger_whatsapp_event_async("ASSIGNED_TECH", {
                        "id": tid,
                        "title": new_title,
                        "userId": new_user_id,
                        "priority": new_priority,
                        "technician": new_tech,
                        "status": new_status
                    })
                elif new_status == "Em Atendimento" and row["status"] != "Em Atendimento":
                    trigger_whatsapp_event_async("TICKET_STARTED", {
                        "id": tid,
                        "title": new_title,
                        "userId": new_user_id,
                        "priority": new_priority,
                        "technician": new_tech,
                        "status": new_status
                    })
                elif new_status == "Resolvido" and row["status"] != "Resolvido":
                    trigger_whatsapp_event_async("TICKET_RESOLVED", {
                        "id": tid,
                        "title": new_title,
                        "userId": new_user_id,
                        "priority": new_priority,
                        "technician": new_tech,
                        "status": new_status,
                        "hoursSpent": new_hours,
                        "problemFound": new_prob_found,
                        "servicePerformed": new_serv_perf
                    })

                self._send_json({"ok": True, "state": fetch_full_state()})
                return

            # 6B. CADASTRAR / ATUALIZAR SOLUÇÃO NO BANCO DE SOLUÇÕES
            if parsed.path == "/api/solutions":
                sol_id = body.get("id") or ("sol-" + str(int(time.time() * 1000)))
                now_iso = datetime.now(timezone.utc).isoformat()
                attachments = body.get("attachments") if isinstance(body.get("attachments"), list) else []
                cur.execute("""
                    INSERT OR REPLACE INTO solutions (
                        id, ticket_id, problem_type_id, title, problem_found,
                        service_performed, technician, hours_spent, attachments_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """, (
                    sol_id,
                    (body.get("ticketId") or "").strip(),
                    (body.get("problemTypeId") or "").strip(),
                    (body.get("title") or "").strip(),
                    (body.get("problemFound") or "").strip(),
                    (body.get("servicePerformed") or "").strip(),
                    (body.get("technician") or "Equipe Técnica").strip(),
                    float(body.get("hoursSpent") or 0),
                    json.dumps(attachments, ensure_ascii=False),
                    now_iso
                ))
                conn.commit()
                self._send_json({"ok": True, "solutionId": sol_id, "state": fetch_full_state()})
                return

            # 6C. ANEXAR OU REMOVER ARQUIVO PDF EM UMA SOLUÇÃO EXISTENTE
            if parsed.path == "/api/solutions/attachments":
                sol_id = (body.get("solutionId") or "").strip()
                action = body.get("action") or "add"
                cur.execute("SELECT * FROM solutions WHERE id = ?;", (sol_id,))
                sol_row = cur.fetchone()

                # Caso a solução tenha sido gerada de um chamado antes da tabela solutions existir
                if not sol_row and sol_id.startswith("sol-auto-"):
                    ticket_id_ref = sol_id.replace("sol-auto-", "")
                    cur.execute("SELECT * FROM tickets WHERE id = ?;", (ticket_id_ref,))
                    t_row = cur.fetchone()
                    if t_row:
                        now_iso = t_row["resolved_at"] or t_row["created_at"]
                        cur.execute("""
                            INSERT INTO solutions (
                                id, ticket_id, problem_type_id, title, problem_found,
                                service_performed, technician, hours_spent, attachments_json, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '[]', ?);
                        """, (
                            sol_id,
                            t_row["id"],
                            t_row["problem_type_id"] or "",
                            t_row["title"],
                            t_row["problem_found"] or "Não especificado",
                            t_row["service_performed"] or "Não especificado",
                            t_row["technician"] or "Equipe Técnica",
                            float(t_row["hours_spent"] or 0),
                            now_iso
                        ))
                        cur.execute("SELECT * FROM solutions WHERE id = ?;", (sol_id,))
                        sol_row = cur.fetchone()

                if not sol_row:
                    self._send_json({"ok": False, "error": "Solução não encontrada."}, 404)
                    return

                atts = json.loads((sol_row["attachments_json"] if "attachments_json" in sol_row.keys() else "[]") or "[]")
                if action == "add":
                    new_att = body.get("attachment")
                    if isinstance(new_att, dict) and new_att.get("dataUrl"):
                        atts.append(new_att)
                elif action == "remove":
                    att_id = body.get("attachmentId")
                    atts = [a for a in atts if a.get("id") != att_id]

                cur.execute(
                    "UPDATE solutions SET attachments_json = ? WHERE id = ?;",
                    (json.dumps(atts, ensure_ascii=False), sol_id)
                )
                conn.commit()
                self._send_json({"ok": True, "state": fetch_full_state()})
                return

            # 7. ADICIONAR NOTA / INTERAÇÃO NO CHAMADO (REGISTRA 1ª RESPOSTA SE FOR DA EQUIPE TÉCNICA)
            if parsed.path == "/api/tickets/note":
                tid = body["ticketId"]
                cur.execute("SELECT * FROM tickets WHERE id = ?;", (tid,))
                row = cur.fetchone()
                if not row:
                    self._send_json({"ok": False, "error": "Chamado não encontrado"}, 404)
                    return
                notes = json.loads(row["notes_json"] or "[]")
                now_iso = datetime.now(timezone.utc).isoformat()
                author_name = body.get("author", "Usuário")
                notes.append({
                    "id": "nt-" + str(int(time.time() * 1000)),
                    "author": author_name,
                    "text": body["text"].strip(),
                    "createdAt": now_iso
                })

                # Se a nota veio de um técnico/admin e o chamado ainda não tem 1ª resposta registrada:
                is_staff_note = bool(body.get("isStaff")) or "técnico" in author_name.lower() or "admin" in author_name.lower()
                curr_first_resp = row["first_responded_at"] if "first_responded_at" in row.keys() else None
                new_first_resp = curr_first_resp
                if is_staff_note and not curr_first_resp:
                    new_first_resp = now_iso

                cur.execute("""
                    UPDATE tickets SET
                        notes_json = ?,
                        first_responded_at = ?
                    WHERE id = ?;
                """, (json.dumps(notes, ensure_ascii=False), new_first_resp, tid))
                conn.commit()
                self._send_json({"ok": True, "state": fetch_full_state()})
                return

            # 7B. MONITORAMENTO DE REDE MIKROTIK (ADMIN)
            if parsed.path == "/api/network/routers":
                name = (body.get("name") or "").strip()
                ip_addr = (body.get("ipAddress") or "").strip()
                if not name or not ip_addr:
                    self._send_json({"ok": False, "error": "Informe o Nome e o IP/Host do MikroTik."}, 400)
                    return

                rid = "mk-" + str(int(time.time() * 1000))
                now_iso = datetime.now(timezone.utc).isoformat()
                proto = (body.get("protocol") or "rest_http").strip()
                default_ports = {"rest_http": 80, "rest_https": 443, "api": 8728, "api_ssl": 8729, "ping_only": 8291}
                port = int(body.get("port") or default_ports.get(proto, 80))
                winbox_port = int(body.get("winboxPort") or 8291)
                wan_links = body.get("wanLinks") or []
                clean_links = []
                for idx, lnk in enumerate(wan_links):
                    if not isinstance(lnk, dict):
                        continue
                    lname = (lnk.get("name") or f"Link {idx+1}").strip()
                    clean_links.append({
                        "id": lnk.get("id") or f"link-{int(time.time()*1000)}-{idx+1}",
                        "name": lname,
                        "interface": (lnk.get("interface") or "").strip(),
                        "pingTarget": (lnk.get("pingTarget") or "8.8.8.8").strip(),
                        "routingMark": (lnk.get("routingMark") or "").strip(),
                        "status": "unknown",
                        "latencyMs": None,
                        "rxMbps": 0,
                        "txMbps": 0,
                        "linkDowns": 0,
                        "lastError": "",
                        "lastChangeAt": None
                    })

                cur.execute("""
                    INSERT INTO mikrotik_routers (
                        id, name, client_id, ip_address, protocol, port, winbox_port,
                        webfig_url, username, password, wan_links_json, check_interval_sec,
                        alert_whatsapp, enabled, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """, (
                    rid,
                    name,
                    (body.get("clientId") or "").strip(),
                    ip_addr,
                    proto,
                    port,
                    winbox_port,
                    (body.get("webfigUrl") or "").strip(),
                    (body.get("username") or "admin").strip(),
                    body.get("password") or "",
                    json.dumps(clean_links, ensure_ascii=False),
                    max(15, int(body.get("checkIntervalSec") or 60)),
                    1 if body.get("alertWhatsapp", True) else 0,
                    1 if body.get("enabled", True) else 0,
                    now_iso
                ))
                conn.commit()
                conn.close()
                # Faz primeira verificação imediata se solicitado
                if body.get("checkNow", True):
                    try:
                        evaluate_and_save_router_check(rid)
                    except Exception:
                        pass
                conn = get_conn()
                self._send_json({"ok": True, "id": rid, "state": fetch_full_state()})
                return

            if parsed.path == "/api/network/routers/update":
                rid = (body.get("id") or "").strip()
                cur.execute("SELECT * FROM mikrotik_routers WHERE id = ?;", (rid,))
                curr = cur.fetchone()
                if not curr:
                    self._send_json({"ok": False, "error": "Roteador MikroTik não encontrado."}, 404)
                    return

                existing_links = {l.get("id"): l for l in json.loads(curr["wan_links_json"] or "[]")}
                if "wanLinks" in body:
                    clean_links = []
                    for idx, lnk in enumerate(body.get("wanLinks") or []):
                        if not isinstance(lnk, dict):
                            continue
                        lid = lnk.get("id") or f"link-{int(time.time()*1000)}-{idx+1}"
                        prev_l = existing_links.get(lid, {})
                        clean_links.append({
                            "id": lid,
                            "name": (lnk.get("name") or f"Link {idx+1}").strip(),
                            "interface": (lnk.get("interface") or "").strip(),
                            "pingTarget": (lnk.get("pingTarget") or "8.8.8.8").strip(),
                            "routingMark": (lnk.get("routingMark") or "").strip(),
                            "status": prev_l.get("status", "unknown"),
                            "latencyMs": prev_l.get("latencyMs"),
                            "rxMbps": prev_l.get("rxMbps", 0),
                            "txMbps": prev_l.get("txMbps", 0),
                            "linkDowns": prev_l.get("linkDowns", 0),
                            "lastError": prev_l.get("lastError", ""),
                            "lastChangeAt": prev_l.get("lastChangeAt")
                        })
                    links_json = json.dumps(clean_links, ensure_ascii=False)
                else:
                    links_json = curr["wan_links_json"]

                # Preserva senha existente se campo vier vazio na edição
                new_password = body.get("password")
                final_password = new_password if (new_password is not None and new_password != "") else curr["password"]

                cur.execute("""
                    UPDATE mikrotik_routers SET
                        name = ?,
                        client_id = ?,
                        ip_address = ?,
                        protocol = ?,
                        port = ?,
                        winbox_port = ?,
                        webfig_url = ?,
                        username = ?,
                        password = ?,
                        wan_links_json = ?,
                        check_interval_sec = ?,
                        alert_whatsapp = ?,
                        enabled = ?
                    WHERE id = ?;
                """, (
                    (body.get("name") or curr["name"]).strip(),
                    (body.get("clientId") if "clientId" in body else curr["client_id"]) or "",
                    (body.get("ipAddress") or curr["ip_address"]).strip(),
                    (body.get("protocol") or curr["protocol"]).strip(),
                    int(body.get("port") or curr["port"] or 80),
                    int(body.get("winboxPort") or curr["winbox_port"] or 8291),
                    (body.get("webfigUrl") if "webfigUrl" in body else curr["webfig_url"]) or "",
                    (body.get("username") or curr["username"]).strip(),
                    final_password,
                    links_json,
                    max(15, int(body.get("checkIntervalSec") or curr["check_interval_sec"] or 60)),
                    1 if (body.get("alertWhatsapp") if "alertWhatsapp" in body else bool(curr["alert_whatsapp"])) else 0,
                    1 if (body.get("enabled") if "enabled" in body else bool(curr["enabled"])) else 0,
                    rid
                ))
                conn.commit()
                self._send_json({"ok": True, "state": fetch_full_state()})
                return

            if parsed.path == "/api/network/routers/check":
                rid = (body.get("routerId") or "").strip()
                if rid and rid != "all":
                    conn.close()
                    tel = evaluate_and_save_router_check(rid)
                    conn = get_conn()
                    self._send_json({"ok": True, "telemetry": tel, "state": fetch_full_state()})
                    return
                else:
                    cur.execute("SELECT id FROM mikrotik_routers WHERE enabled = 1;")
                    ids = [r["id"] for r in cur.fetchall()]
                    conn.close()
                    for item_id in ids:
                        try:
                            evaluate_and_save_router_check(item_id)
                        except Exception:
                            pass
                    conn = get_conn()
                    self._send_json({"ok": True, "checkedCount": len(ids), "state": fetch_full_state()})
                    return

            if parsed.path == "/api/network/routers/discover":
                rid = (body.get("routerId") or "").strip()
                cfg = dict(body)
                if rid:
                    cur.execute("SELECT * FROM mikrotik_routers WHERE id = ?;", (rid,))
                    row = cur.fetchone()
                    if row:
                        base_cfg = _row_to_router_cfg(row)
                        # Permite sobrescrever campos do formulário mantendo a senha salva se vazio
                        for k in ("ipAddress", "protocol", "port", "username"):
                            if body.get(k):
                                base_cfg[k] = body[k]
                        if body.get("password"):
                            base_cfg["password"] = body["password"]
                        cfg = base_cfg
                conn.close()
                res = mikrotik_monitor.discover_mikrotik_interfaces(cfg)
                conn = get_conn()
                self._send_json(res, 200 if res.get("ok") else 400)
                return

            if parsed.path == "/api/network/routers/ping":
                rid = (body.get("routerId") or "").strip()
                cur.execute("SELECT * FROM mikrotik_routers WHERE id = ?;", (rid,))
                row = cur.fetchone()
                if not row:
                    self._send_json({"ok": False, "error": "Roteador não encontrado."}, 404)
                    return
                cfg = _row_to_router_cfg(row)
                conn.close()
                res = mikrotik_monitor.run_router_ping_diagnostic(
                    cfg,
                    target=(body.get("target") or "8.8.8.8").strip(),
                    interface=(body.get("interface") or "").strip(),
                    routing_table=(body.get("routingMark") or "").strip(),
                    count=min(6, max(1, int(body.get("count") or 4)))
                )
                conn = get_conn()
                self._send_json({"ok": True, "result": res})
                return

            if parsed.path == "/api/network/routers/simulate":
                rid = (body.get("routerId") or "").strip()
                sim_type = (body.get("type") or "").strip().upper()
                cur.execute("SELECT * FROM mikrotik_routers WHERE id = ?;", (rid,))
                row = cur.fetchone()
                if not row:
                    self._send_json({"ok": False, "error": "Roteador não encontrado."}, 404)
                    return

                r_name = row["name"]
                r_ip = row["ip_address"]
                send_wa = bool(row["alert_whatsapp"])
                links = json.loads(row["wan_links_json"] or "[]")
                tel = json.loads(row["last_telemetry_json"] or "{}")
                now_iso = datetime.now(timezone.utc).isoformat()

                if sim_type == "LINK_DOWN":
                    if not links:
                        links = [{"id": "link-1", "name": "Link 1 - Principal", "interface": "ether1", "pingTarget": "8.8.8.8", "status": "offline", "latencyMs": None}]
                    else:
                        links[0]["status"] = "offline"
                        links[0]["latencyMs"] = None
                        links[0]["lastError"] = "[TESTE SIMULADO] Sem resposta de internet"
                        links[0]["lastChangeAt"] = now_iso
                        if len(links) > 1:
                            links[1]["status"] = "online"
                            links[1]["latencyMs"] = 14.2
                    up_cnt = sum(1 for l in links if l.get("status") == "online")
                    inet_st = "degraded" if up_cnt > 0 else "offline"
                    cur.execute(
                        "UPDATE mikrotik_routers SET is_online = 1, internet_status = ?, wan_links_json = ?, last_checked_at = ? WHERE id = ?;",
                        (inet_st, json.dumps(links, ensure_ascii=False), now_iso, rid)
                    )
                    create_network_alert(
                        cur, rid, r_name, r_ip,
                        "LINK_DOWN", "critical",
                        f"[SIMULAÇÃO] Queda de Link: {links[0]['name']} CAIU!",
                        "Teste de alerta de queda de link disparado manualmente pelo Administrador.",
                        link_name=links[0]["name"],
                        send_whatsapp=send_wa
                    )
                elif sim_type == "LINK_UP":
                    for l in links:
                        l["status"] = "online"
                        l["latencyMs"] = l.get("latencyMs") or 11.5
                        l["lastError"] = ""
                        l["lastChangeAt"] = now_iso
                    cur.execute(
                        "UPDATE mikrotik_routers SET is_online = 1, internet_status = 'online', security_status = 'safe', wan_links_json = ?, last_checked_at = ? WHERE id = ?;",
                        (json.dumps(links, ensure_ascii=False), now_iso, rid)
                    )
                    create_network_alert(
                        cur, rid, r_name, r_ip,
                        "LINK_UP", "resolved",
                        f"[SIMULAÇÃO] Todos os Links de {r_name} estão ONLINE!",
                        "Teste de normalização de links concluído com sucesso.",
                        link_name=links[0]["name"] if links else "WAN",
                        send_whatsapp=send_wa
                    )
                elif sim_type in ("ATTACK_BRUTEFORCE", "ATTACK_DDOS"):
                    fake_ip = "185.220.101.47" if sim_type == "ATTACK_BRUTEFORCE" else "45.155.205.91"
                    title = (
                        "[SIMULAÇÃO] Ataque Brute-Force Winbox/SSH Detectado (24 tentativas)"
                        if sim_type == "ATTACK_BRUTEFORCE"
                        else "[SIMULAÇÃO] Possível Ataque DDoS / SYN Flood (+12.400 pacotes dropados)"
                    )
                    details = (
                        f"Múltiplas tentativas de login inválido originadas de {fake_ip} bloqueadas no Firewall."
                        if sim_type == "ATTACK_BRUTEFORCE"
                        else f"Pico anômalo de conexões (9.420 ativas) e pacotes descartados originados de {fake_ip}."
                    )
                    sec_obj = tel.get("security") or {}
                    sec_obj["securityStatus"] = "attack"
                    sec_obj["attackers"] = [
                        {"ip": fake_ip, "reasons": ["Simulação de Ataque" if sim_type == "ATTACK_DDOS" else "Brute-Force Winbox/SSH"], "count": 24, "source": "simulação"}
                    ] + (sec_obj.get("attackers") or [])[:10]
                    sec_obj["threats"] = [{
                        "type": sim_type,
                        "severity": "critical",
                        "title": title,
                        "details": details,
                        "sourceIp": fake_ip
                    }]
                    tel["security"] = sec_obj
                    cur.execute("""
                        UPDATE mikrotik_routers SET
                            is_online = 1,
                            security_status = 'attack',
                            brute_force_count = CASE WHEN ? = 'ATTACK_BRUTEFORCE' THEN brute_force_count + 24 ELSE brute_force_count END,
                            blacklist_count = blacklist_count + 1,
                            firewall_drops_delta = CASE WHEN ? = 'ATTACK_DDOS' THEN 12400 ELSE firewall_drops_delta END,
                            last_telemetry_json = ?,
                            last_checked_at = ?
                        WHERE id = ?;
                    """, (sim_type, sim_type, json.dumps(tel, ensure_ascii=False), now_iso, rid))
                    create_network_alert(
                        cur, rid, r_name, r_ip,
                        sim_type, "critical",
                        title, details,
                        source_ip=fake_ip,
                        send_whatsapp=send_wa
                    )
                else:
                    self._send_json({"ok": False, "error": "Tipo de simulação inválido."}, 400)
                    return

                conn.commit()
                self._send_json({"ok": True, "state": fetch_full_state()})
                return

            if parsed.path == "/api/network/alerts/ack":
                if body.get("clear"):
                    cur.execute("DELETE FROM network_alerts;")
                elif body.get("all"):
                    cur.execute("UPDATE network_alerts SET acknowledged = 1;")
                elif body.get("alertId"):
                    cur.execute("UPDATE network_alerts SET acknowledged = 1 WHERE id = ?;", (body["alertId"],))
                conn.commit()
                self._send_json({"ok": True, "state": fetch_full_state()})
                return

            # 8. ZERAR TODO O BANCO DE DADOS
            if parsed.path == "/api/reset":
                cur.execute("DELETE FROM solutions;")
                cur.execute("DELETE FROM tickets;")
                cur.execute("DELETE FROM equipment;")
                cur.execute("DELETE FROM problem_types;")
                cur.execute("DELETE FROM users;")
                cur.execute("DELETE FROM clients;")
                cur.execute("""
                    UPDATE contract SET
                        client_name = '',
                        cnpj = '',
                        contract_number = '',
                        monthly_hours_quota = 0,
                        sla_target_percent = 95,
                        manager_name = ''
                    WHERE id = 1;
                """)
                conn.commit()
                self._send_json({"ok": True, "state": fetch_full_state()})
                return

            self._send_json({"ok": False, "error": "Rota não encontrada"}, 404)
        except sqlite3.IntegrityError as e:
            self._send_json({"ok": False, "error": f"Registro duplicado ou inválido: {str(e)}"}, 400)
        except Exception as e:
            self._send_json({"ok": False, "error": str(e)}, 500)
        finally:
            conn.close()

    def do_DELETE(self):
        parsed = urlparse(self.path)
        parts = parsed.path.strip("/").split("/")
        # Ex: /api/clients/<id>, /api/users/<id>, /api/problems/<id>, /api/tickets/<id>, /api/solutions/<id>, /api/equipment/<id>
        if len(parts) == 3 and parts[0] == "api":
            resource, item_id = parts[1], parts[2]
            conn = get_conn()
            cur = conn.cursor()
            if resource == "clients":
                cur.execute("DELETE FROM clients WHERE id = ?;", (item_id,))
            elif resource == "users":
                cur.execute("DELETE FROM users WHERE id = ?;", (item_id,))
            elif resource == "equipment":
                cur.execute("DELETE FROM equipment WHERE id = ?;", (item_id,))
            elif resource == "problems":
                cur.execute("DELETE FROM problem_types WHERE id = ?;", (item_id,))
            elif resource == "tickets":
                cur.execute("DELETE FROM tickets WHERE id = ?;", (item_id,))
            elif resource == "solutions":
                cur.execute("DELETE FROM solutions WHERE id = ?;", (item_id,))
            elif resource == "network-routers":
                cur.execute("DELETE FROM network_alerts WHERE router_id = ?;", (item_id,))
                cur.execute("DELETE FROM mikrotik_routers WHERE id = ?;", (item_id,))
            conn.commit()
            conn.close()
            self._send_json({"ok": True, "state": fetch_full_state()})
            return
        self._send_json({"ok": False, "error": "Rota DELETE inválida"}, 404)


if __name__ == "__main__":
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    init_db()
    threading.Thread(target=network_monitor_daemon_loop, daemon=True).start()
    server = ThreadingHTTPServer((HOST, PORT), AppRequestHandler)
    print(f"Servidor SQLite (Multi-Thread) iniciado em http://{HOST}:{PORT}")
    print(f"Monitoramento de Rede MikroTik ativo em segundo plano.")
    print(f"Banco de dados salvo em: {DB_PATH}")
    server.serve_forever()
