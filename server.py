from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from typing import Dict, List, Optional
import uvicorn
import json
import time
import uuid
import os
import requests

app = FastAPI()

# ============================================
# 🔥 إعداد Firebase
# ============================================

FIREBASE_URL = "https://alphacoreexe-chat-default-rtdb.firebaseio.com"

def fb_post(path: str, data: dict):
    """إرسال بيانات إلى Firebase"""
    url = f"{FIREBASE_URL}/{path}.json"
    try:
        response = requests.post(url, json=data)
        return response.json() if response.status_code == 200 else None
    except:
        return None

def fb_get(path: str):
    """جلب بيانات من Firebase"""
    url = f"{FIREBASE_URL}/{path}.json"
    try:
        response = requests.get(url)
        return response.json() if response.status_code == 200 else None
    except:
        return None

def fb_put(path: str, data: dict):
    """تحديث بيانات في Firebase"""
    url = f"{FIREBASE_URL}/{path}.json"
    try:
        response = requests.put(url, json=data)
        return response.json() if response.status_code == 200 else None
    except:
        return None

def fb_delete(path: str):
    """حذف بيانات من Firebase"""
    url = f"{FIREBASE_URL}/{path}.json"
    try:
        response = requests.delete(url)
        return response.status_code == 200
    except:
        return False

# ============================================
# 👑 المالك
# ============================================

OWNERS = {"9742578249": "knox_small"}

# ============================================
# 📡 إدارة الاتصالات
# ============================================

class ConnectionManager:
    def __init__(self):
        self.clients: Dict[str, WebSocket] = {}
        self.users: Dict[str, Dict] = {}

    async def connect(self, client_id: str, websocket: WebSocket):
        await websocket.accept()
        self.clients[client_id] = websocket
        self.users[client_id] = {"username": None, "user_id": None, "server_id": None}

    def disconnect(self, client_id: str):
        self.clients.pop(client_id, None)
        self.users.pop(client_id, None)

    async def send(self, client_id: str, data: dict):
        if client_id in self.clients:
            try:
                await self.clients[client_id].send_text(json.dumps(data))
                return True
            except:
                pass
        return False

    async def send_to_user(self, username: str, data: dict):
        for cid, ws in self.clients.items():
            if self.users.get(cid, {}).get("username") == username:
                try:
                    await ws.send_text(json.dumps(data))
                    return True
                except:
                    pass
        return False

    async def broadcast(self, data: dict, exclude: str = None):
        for cid, ws in self.clients.items():
            if cid != exclude:
                try:
                    await ws.send_text(json.dumps(data))
                except:
                    pass

manager = ConnectionManager()

# ============================================
# 🚀 WebSocket
# ============================================

@app.websocket("/chat")
async def websocket_endpoint(websocket: WebSocket):
    client_id = str(uuid.uuid4())[:8]
    await manager.connect(client_id, websocket)

    try:
        while True:
            data = await websocket.receive_text()
            await handle_message(client_id, data)
    except WebSocketDisconnect:
        manager.disconnect(client_id)

# ============================================
# 📨 معالجة الرسائل
# ============================================

async def handle_message(client_id: str, raw_data: str):
    try:
        data = json.loads(raw_data)
    except:
        return

    msg_type = data.get("type")
    user = manager.users.get(client_id, {})
    username = user.get("username")
    user_id = user.get("user_id")
    server_id = user.get("server_id")
    is_owner = user_id in OWNERS

    # ============================================
    # 🔐 مصادقة
    # ============================================
    if msg_type == "auth":
        uid = data.get("userId")
        uname = data.get("username", "Guest")
        sid = data.get("serverId", "Unknown")

        user["username"] = uname
        user["user_id"] = uid
        user["server_id"] = sid
        manager.users[client_id] = user

        # حفظ المستخدم في Firebase
        fb_put(f"users/{uid}", {
            "username": uname,
            "server_id": sid,
            "last_seen": time.time(),
            "is_owner": uid in OWNERS
        })

        await manager.send(client_id, {
            "type": "system",
            "message": f"👋 Welcome {uname}!",
            "isOwner": uid in OWNERS
        })

        await send_players(client_id)
        return

    # ============================================
    # 💬 رسالة
    # ============================================
    if msg_type == "chat":
        if not user_id:
            return

        text = data.get("message", "")
        mode = data.get("mode", "global")
        target = data.get("target")

        msg_data = {
            "id": str(uuid.uuid4()),
            "username": username or "Unknown",
            "user_id": user_id,
            "message": text,
            "mode": mode,
            "target": target,
            "server_id": server_id or "Unknown",
            "timestamp": time.time(),
            "is_owner": is_owner
        }

        # حفظ الرسالة في Firebase
        fb_post(f"messages/{mode}", msg_data)

        broadcast_data = {
            "type": "chat",
            "username": username,
            "user_id": user_id,
            "message": text,
            "mode": mode,
            "target": target,
            "timestamp": time.time(),
            "is_owner": is_owner
        }

        if mode == "global":
            await manager.broadcast(broadcast_data, exclude=client_id)
        elif mode == "private" and target:
            await manager.send(client_id, {**broadcast_data, "is_own": True})
            await manager.send_to_user(target, {**broadcast_data, "is_own": False})
        return

    # ============================================
    # 👑 أوامر المالك
    # ============================================
    if msg_type.startswith("admin_"):
        if not is_owner:
            await manager.send(client_id, {"type": "system", "message": "❌ Only Owner!"})
            return

        target_name = data.get("target")
        
        # جلب المستخدم من Firebase
        users = fb_get("users")
        target_id = None
        for uid, info in (users or {}).items():
            if info.get("username") == target_name:
                target_id = uid
                break

        if not target_id:
            await manager.send(client_id, {"type": "system", "message": f"❌ {target_name} not found!"})
            return

        if msg_type == "admin_mute":
            fb_put(f"users/{target_id}/is_muted", True)
            await manager.send(client_id, {"type": "system", "message": f"🔇 {target_name} muted!"})
            await manager.send_to_user(target_name, {"type": "system", "message": "🔇 You are muted!"})

        elif msg_type == "admin_unmute":
            fb_put(f"users/{target_id}/is_muted", False)
            await manager.send(client_id, {"type": "system", "message": f"🔊 {target_name} unmuted!"})
            await manager.send_to_user(target_name, {"type": "system", "message": "🔊 You are unmuted!"})

        elif msg_type == "admin_ban":
            fb_put(f"users/{target_id}/is_banned", True)
            await manager.send(client_id, {"type": "system", "message": f"🚫 {target_name} banned!"})
            await manager.send_to_user(target_name, {"type": "system", "message": "🚫 You are banned!"})

        elif msg_type == "admin_unban":
            fb_put(f"users/{target_id}/is_banned", False)
            await manager.send(client_id, {"type": "system", "message": f"✅ {target_name} unbanned!"})
            await manager.send_to_user(target_name, {"type": "system", "message": "✅ You are unbanned!"})

        elif msg_type == "admin_kick":
            await manager.send_to_user(target_name, {"type": "system", "message": "👢 You are kicked!"})
            await manager.send(client_id, {"type": "system", "message": f"👢 {target_name} kicked!"})

        elif msg_type == "admin_list":
            users = fb_get("users")
            if users:
                names = []
                for uid, info in users.items():
                    muted = info.get("is_muted", False)
                    banned = info.get("is_banned", False)
                    names.append(f"{info.get('username', uid)} {'🔇' if muted else ''} {'🚫' if banned else ''}")
                await manager.send(client_id, {"type": "system", "message": f"👥 Players: {', '.join(names) if names else 'None'}"})
            else:
                await manager.send(client_id, {"type": "system", "message": "👥 No players found"})
        return

    # ============================================
    # 📋 قائمة اللاعبين
    # ============================================
    if msg_type == "list_players":
        await send_players(client_id)

# ============================================
# 📋 إرسال قائمة اللاعبين
# ============================================

async def send_players(client_id: str):
    players = []
    for cid, user in manager.users.items():
        if user.get("username"):
            players.append({
                "username": user.get("username"),
                "user_id": user.get("user_id"),
                "is_owner": user.get("user_id") in OWNERS
            })

    await manager.send(client_id, {
        "type": "player_list",
        "players": players
    })

# ============================================
# 🚀 تشغيل السيرفر
# ============================================

if __name__ == "__main__":
    port = int(os.getenv("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)
  