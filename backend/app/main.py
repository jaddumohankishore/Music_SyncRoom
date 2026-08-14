import math
import os
import secrets
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
load_dotenv()

from fastapi import FastAPI, Depends, HTTPException, UploadFile, File, Form, WebSocket, WebSocketDisconnect, Header
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .database import Base, engine, get_db, SessionLocal
from .models import User, Room, RoomMember, Song, QueueItem, QueueRequest
from .storage import STORAGE_MODE, LOCAL_UPLOAD_DIR, public_url, save_upload, delete as delete_stored_file, validate_config

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR.parent / "frontend"
UPLOAD_DIR = LOCAL_UPLOAD_DIR
if STORAGE_MODE == "local":
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
validate_config()
Base.metadata.create_all(bind=engine)

app = FastAPI(title="LiSync", version="0.4.0")
if STORAGE_MODE == "local":
    app.mount("/uploads", StaticFiles(directory=str(UPLOAD_DIR)), name="uploads")

ALLOWED_EXTENSIONS = {".mp3", ".wav", ".ogg", ".m4a", ".aac"}
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "50"))
SYNC_LEAD_MS = int(os.getenv("SYNC_LEAD_MS", "900"))
SYNC_PREPARE_TIMEOUT_MS = int(os.getenv("SYNC_PREPARE_TIMEOUT_MS", "5000"))


class ConnectionManager:
    def __init__(self):
        self.rooms: dict[int, set[WebSocket]] = {}
        self.users: dict[int, dict[WebSocket, int]] = {}
        self.ready: dict[int, dict[int, int]] = {}
        self.pending_play: dict[int, dict] = {}

    async def connect(self, room_id: int, websocket: WebSocket, user_id: int):
        await websocket.accept()
        self.rooms.setdefault(room_id, set()).add(websocket)
        self.users.setdefault(room_id, {})[websocket] = user_id
        self.ready.setdefault(room_id, {})

    def disconnect(self, room_id: int, websocket: WebSocket):
        user_id = self.users.get(room_id, {}).pop(websocket, None)
        if user_id is not None:
            self.ready.get(room_id, {}).pop(user_id, None)
        if room_id in self.rooms:
            self.rooms[room_id].discard(websocket)
            if not self.rooms[room_id]:
                self.rooms.pop(room_id, None)
                self.users.pop(room_id, None)
                self.ready.pop(room_id, None)
                self.pending_play.pop(room_id, None)

    async def broadcast(self, room_id: int, message: dict):
        dead = []
        for ws in list(self.rooms.get(room_id, set())):
            try:
                await ws.send_json(message)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(room_id, ws)


manager = ConnectionManager()


def epoch(dt):
    if not dt:
        return time.time()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def current_position(room: Room, now=None):
    pos = max(0.0, float(room.position or 0))
    if room.is_playing:
        now = now or time.time()
        return pos + max(0.0, now - epoch(room.state_updated_at)) * float(room.playback_rate or 1.0)
    return pos


def public_user(user):
    return {"id": user.id, "display_name": user.display_name}


def get_current_guest(
    x_lisync_guest_id: str | None = Header(default=None, alias="X-LiSync-Guest-ID"),
    db: Session = Depends(get_db),
):
    guest_id = (x_lisync_guest_id or "").strip()
    if not guest_id or len(guest_id) > 80:
        raise HTTPException(400, "A valid LiSync guest identity is required")
    user = db.query(User).filter_by(guest_id=guest_id).first()
    if user:
        return user
    suffix = secrets.token_hex(3).upper()
    user = User(guest_id=guest_id, display_name=f"Listener {suffix}")
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def public_song(song: Song):
    return {
        "id": song.id,
        "title": song.title,
        "artist": song.artist or "",
        "filename": song.original_filename,
        "url": public_url(song.file_path),
    }


def public_room(room: Room):
    now = time.time()
    anchor = epoch(room.state_updated_at)
    return {
        "id": room.id,
        "code": room.code,
        "name": room.name,
        "admin_id": room.admin_id,
        "is_playing": room.is_playing,
        "current_song_id": room.current_song_id,
        "position": current_position(room, now),
        "state_updated_at": epoch(room.state_updated_at),
        "server_time": now,
        "play_at": anchor if room.is_playing else now,
        "playback_rate": float(room.playback_rate or 1.0),
        "repeat_mode": room.repeat_mode or "off",
        "shuffle": bool(room.shuffle),
        "loop_start": room.loop_start,
        "loop_end": room.loop_end,
    }


def require_member(db: Session, room: Room, user: User, accepted_only=True):
    member = db.query(RoomMember).filter_by(room_id=room.id, user_id=user.id).first()
    if not member or (accepted_only and member.status != "ACCEPTED"):
        raise HTTPException(403, "You are not an accepted member of this room")
    return member


def queue_payload(db: Session, room: Room):
    items = db.query(QueueItem).filter_by(room_id=room.id).order_by(QueueItem.position.asc(), QueueItem.id.asc()).all()
    return [
        {"id": item.id, "position": item.position, "song": public_song(item.song)}
        for item in items
    ]


def room_payload(db: Session, room: Room):
    members = db.query(RoomMember).filter_by(room_id=room.id, status="ACCEPTED").all()
    pending = db.query(RoomMember).filter_by(room_id=room.id, status="PENDING").all()
    queue_requests = db.query(QueueRequest).filter_by(room_id=room.id, status="PENDING").order_by(QueueRequest.created_at.asc()).all()
    return {
        "room": public_room(room),
        "admin": public_user(db.get(User, room.admin_id)),
        "members": [{"id": m.user_id, "display_name": m.user.display_name, "is_admin": m.user_id == room.admin_id} for m in members],
        "pending": [{"id": m.user_id, "display_name": m.user.display_name} for m in pending],
        "queue_requests": [
            {"id": r.id, "song": public_song(r.song), "requester": public_user(r.requester), "created_at": epoch(r.created_at)}
            for r in queue_requests
        ],
        "current_song": public_song(room.current_song) if room.current_song else None,
        "queue": queue_payload(db, room),
    }


def renumber_queue(db: Session, room_id: int):
    items = db.query(QueueItem).filter_by(room_id=room_id).order_by(QueueItem.position.asc(), QueueItem.id.asc()).all()
    for idx, item in enumerate(items):
        item.position = idx
    return items


def set_current_from_queue(db: Session, room: Room, queue_item: QueueItem, playing=False):
    room.current_song_id = queue_item.song_id
    room.position = 0.0
    room.is_playing = playing
    room.loop_start = None
    room.loop_end = None
    room.state_updated_at = datetime.now(timezone.utc) + (
        timedelta(milliseconds=SYNC_LEAD_MS) if playing else timedelta(0)
    )


class CreateRoomRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class ActionRequest(BaseModel):
    user_id: Optional[int] = None
    song_id: Optional[int] = None
    position: Optional[float] = None


@app.get("/api/me")
def me(user: User = Depends(get_current_guest)):
    return public_user(user)


@app.get("/")
def index():
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/{page}.html")
def page(page: str):
    allowed = {"dashboard", "room"}
    if page not in allowed:
        raise HTTPException(404)
    return FileResponse(FRONTEND_DIR / f"{page}.html")


app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR / "static")), name="static")


def unique_code(db: Session):
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    for _ in range(100):
        code = "".join(secrets.choice(alphabet) for _ in range(6))
        if not db.query(Room).filter_by(code=code).first():
            return code
    raise HTTPException(500, "Could not generate room code")


@app.post("/api/rooms")
def create_room(data: CreateRoomRequest, user: User = Depends(get_current_guest), db: Session = Depends(get_db)):
    room = Room(code=unique_code(db), name=data.name.strip(), admin_id=user.id)
    db.add(room)
    db.commit()
    db.refresh(room)
    db.add(RoomMember(room_id=room.id, user_id=user.id, status="ACCEPTED"))
    db.commit()
    return room_payload(db, room)


@app.get("/api/rooms/{code}")
def get_room(code: str, user: User = Depends(get_current_guest), db: Session = Depends(get_db)):
    room = db.query(Room).filter_by(code=code.upper()).first()
    if not room:
        raise HTTPException(404, "Room not found")
    require_member(db, room, user)
    return room_payload(db, room)


@app.post("/api/rooms/{code}/request")
async def request_join(code: str, user: User = Depends(get_current_guest), db: Session = Depends(get_db)):
    room = db.query(Room).filter_by(code=code.upper()).first()
    if not room:
        raise HTTPException(404, "Room not found")
    existing = db.query(RoomMember).filter_by(room_id=room.id, user_id=user.id).first()
    if existing:
        existing.status = "ACCEPTED"
    else:
        db.add(RoomMember(room_id=room.id, user_id=user.id, status="ACCEPTED"))
    db.commit()
    await manager.broadcast(room.id, {"type": "ROOM_REFRESH"})
    return {"message": "Joined room", "status": "ACCEPTED"}


@app.post("/api/rooms/{code}/accept")
async def accept_join(code: str, data: ActionRequest, user: User = Depends(get_current_guest), db: Session = Depends(get_db)):
    room = db.query(Room).filter_by(code=code.upper()).first()
    if not room or room.admin_id != user.id:
        raise HTTPException(403, "Only the room admin can accept requests")
    member = db.query(RoomMember).filter_by(room_id=room.id, user_id=data.user_id).first()
    if not member or member.status != "PENDING":
        raise HTTPException(404, "Pending request not found")
    member.status = "ACCEPTED"
    db.commit()
    await manager.broadcast(room.id, {"type": "ROOM_REFRESH"})
    return {"message": "User accepted"}


@app.post("/api/rooms/{code}/reject")
async def reject_join(code: str, data: ActionRequest, user: User = Depends(get_current_guest), db: Session = Depends(get_db)):
    member = db.query(RoomMember).join(Room).filter(
        Room.code == code.upper(), Room.admin_id == user.id, RoomMember.user_id == data.user_id
    ).first()
    if not member:
        raise HTTPException(404, "Pending request not found")
    room_id = member.room_id
    db.delete(member)
    db.commit()
    await manager.broadcast(room_id, {"type": "ROOM_REFRESH"})
    return {"message": "User rejected"}


@app.post("/api/rooms/{code}/queue-request")
async def request_queue_song(code: str, data: ActionRequest, user: User = Depends(get_current_guest), db: Session = Depends(get_db)):
    room = db.query(Room).filter_by(code=code.upper()).first()
    if not room:
        raise HTTPException(404, "Room not found")
    require_member(db, room, user)
    if not data.song_id:
        raise HTTPException(400, "song_id is required")
    song = db.get(Song, data.song_id)
    if not song or song.owner_id != user.id:
        raise HTTPException(403, "You can only request songs from your own library")
    if db.query(QueueItem).filter_by(room_id=room.id, song_id=song.id).first():
        raise HTTPException(400, "That song is already in the room queue")
    existing = db.query(QueueRequest).filter_by(room_id=room.id, song_id=song.id, requester_id=user.id, status="PENDING").first()
    if existing:
        return {"message": "Request already pending", "status": "PENDING"}
    db.add(QueueRequest(room_id=room.id, song_id=song.id, requester_id=user.id, status="PENDING"))
    db.commit()
    await manager.broadcast(room.id, {"type": "ROOM_REFRESH"})
    return {"message": "Song request sent to the admin", "status": "PENDING"}


@app.post("/api/rooms/{code}/queue-request/{request_id}/accept")
async def accept_queue_request(code: str, request_id: int, user: User = Depends(get_current_guest), db: Session = Depends(get_db)):
    room = db.query(Room).filter_by(code=code.upper()).first()
    if not room or room.admin_id != user.id:
        raise HTTPException(403, "Only the room admin can accept song requests")
    request = db.query(QueueRequest).filter_by(id=request_id, room_id=room.id, status="PENDING").first()
    if not request:
        raise HTTPException(404, "Song request not found")
    if not db.get(Song, request.song_id):
        db.delete(request)
        db.commit()
        raise HTTPException(404, "Requested song no longer exists")
    if not db.query(QueueItem).filter_by(room_id=room.id, song_id=request.song_id).first():
        max_pos = db.query(QueueItem).filter_by(room_id=room.id).count()
        db.add(QueueItem(room_id=room.id, song_id=request.song_id, position=max_pos, added_by=user.id))
        db.flush()
        if not room.current_song_id:
            first = db.query(QueueItem).filter_by(room_id=room.id).order_by(QueueItem.position.asc()).first()
            if first:
                set_current_from_queue(db, room, first, playing=False)
    request.status = "APPROVED"
    db.commit()
    await manager.broadcast(room.id, {"type": "STATE", **room_payload(db, room)})
    return {"message": "Song added to room queue"}


@app.post("/api/rooms/{code}/queue-request/{request_id}/reject")
async def reject_queue_request(code: str, request_id: int, user: User = Depends(get_current_guest), db: Session = Depends(get_db)):
    room = db.query(Room).filter_by(code=code.upper()).first()
    if not room or room.admin_id != user.id:
        raise HTTPException(403, "Only the room admin can reject song requests")
    request = db.query(QueueRequest).filter_by(id=request_id, room_id=room.id, status="PENDING").first()
    if not request:
        raise HTTPException(404, "Song request not found")
    request.status = "REJECTED"
    db.commit()
    await manager.broadcast(room.id, {"type": "ROOM_REFRESH"})
    return {"message": "Song request rejected"}


@app.get("/api/songs")
def songs(user: User = Depends(get_current_guest), db: Session = Depends(get_db)):
    return [public_song(s) for s in db.query(Song).filter_by(owner_id=user.id).order_by(Song.created_at.desc()).all()]


@app.post("/api/songs/upload")
async def upload_song(
    file: UploadFile = File(...),
    title: Optional[str] = Form(None),
    artist: Optional[str] = Form(None),
    user: User = Depends(get_current_guest),
    db: Session = Depends(get_db),
):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(400, f"Unsupported file type. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}")
    safe_name = f"{user.id}_{secrets.token_hex(12)}{ext}"
    destination = UPLOAD_DIR / safe_name
    size = 0
    try:
        with destination.open("wb") as out:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_MB * 1024 * 1024:
                    raise HTTPException(413, f"File is larger than {MAX_UPLOAD_MB} MB")
                out.write(chunk)
        stored_path = save_upload(destination, file.filename or safe_name, file.content_type, user.id)
    except HTTPException:
        destination.unlink(missing_ok=True)
        raise
    except Exception as exc:
        destination.unlink(missing_ok=True)
        raise HTTPException(500, f"Storage upload failed: {exc}")
    song = Song(
        owner_id=user.id,
        title=(title or Path(file.filename).stem)[:255],
        artist=(artist or "")[:255],
        original_filename=(file.filename or safe_name)[:255],
        file_path=stored_path,
    )
    db.add(song)
    db.commit()
    db.refresh(song)
    return public_song(song)


@app.delete("/api/songs/{song_id}")
def delete_song(song_id: int, user: User = Depends(get_current_guest), db: Session = Depends(get_db)):
    song = db.get(Song, song_id)
    if not song or song.owner_id != user.id:
        raise HTTPException(404, "Song not found")
    if db.query(Room).filter_by(current_song_id=song.id).count() or db.query(QueueItem).filter_by(song_id=song.id).count():
        raise HTTPException(400, "Song is currently used by a room queue")
    delete_stored_file(song.file_path)
    db.delete(song)
    db.commit()
    return {"message": "Song deleted"}


@app.post("/api/rooms/{code}/leave")
async def leave_room(code: str, user: User = Depends(get_current_guest), db: Session = Depends(get_db)):
    room = db.query(Room).filter_by(code=code.upper()).first()
    if not room:
        raise HTTPException(404, "Room not found")
    member = db.query(RoomMember).filter_by(room_id=room.id, user_id=user.id, status="ACCEPTED").first()
    if not member:
        raise HTTPException(403, "You are not a member")
    if room.admin_id == user.id:
        remaining = db.query(RoomMember).filter(
            RoomMember.room_id == room.id,
            RoomMember.status == "ACCEPTED",
            RoomMember.user_id != user.id,
        ).order_by(RoomMember.joined_at.asc()).all()
        if remaining:
            room.admin_id = remaining[0].user_id
            db.delete(member)
            db.commit()
            await manager.broadcast(room.id, {"type": "ROOM_REFRESH"})
            return {"message": "Left room", "new_admin_id": room.admin_id}
        db.delete(member)
        db.delete(room)
        db.commit()
        return {"message": "Room closed"}
    db.delete(member)
    db.commit()
    await manager.broadcast(room.id, {"type": "ROOM_REFRESH"})
    return {"message": "Left room"}


@app.get("/health")
def health():
    return {"status": "ok", "version": "0.4.0", "storage": STORAGE_MODE}


async def start_pending_play(room_id: int, db: Session, token: str | None = None):
    pending = manager.pending_play.get(room_id)
    if not pending or (token and pending.get("token") != token):
        return False
    room = db.query(Room).filter_by(id=room_id).first()
    if not room:
        manager.pending_play.pop(room_id, None)
        return False
    room.position = max(0.0, float(pending.get("position", 0.0)))
    room.is_playing = True
    room.state_updated_at = datetime.now(timezone.utc) + timedelta(milliseconds=SYNC_LEAD_MS)
    manager.pending_play.pop(room_id, None)
    db.commit()
    db.refresh(room)
    await manager.broadcast(room_id, {"type": "STATE", **room_payload(db, room)})
    return True


def all_connected_ready(room_id: int, song_id: int) -> bool:
    connected = set(manager.users.get(room_id, {}).values())
    if not connected:
        return False
    ready = manager.ready.get(room_id, {})
    return all(ready.get(user_id) == song_id for user_id in connected)


async def prepare_play(room_id: int, db: Session, position: float):
    room = db.query(Room).filter_by(id=room_id).first()
    if not room or not room.current_song_id:
        return
    token = secrets.token_hex(8)
    manager.pending_play[room_id] = {
        "token": token,
        "song_id": room.current_song_id,
        "position": max(0.0, position),
        "deadline": time.monotonic() + SYNC_PREPARE_TIMEOUT_MS / 1000.0,
    }
    room.position = max(0.0, position)
    room.is_playing = False
    room.state_updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(room)
    await manager.broadcast(room_id, {
        "type": "PREPARE_PLAY",
        "token": token,
        "song_id": room.current_song_id,
        "position": room.position,
        "deadline_ms": SYNC_PREPARE_TIMEOUT_MS,
    })
    await manager.broadcast(room_id, {"type": "STATE", **room_payload(db, room)})

    async def timeout_start():
        await asyncio.sleep(SYNC_PREPARE_TIMEOUT_MS / 1000.0)
        if manager.pending_play.get(room_id, {}).get("token") == token:
            timeout_db = SessionLocal()
            try:
                await start_pending_play(room_id, timeout_db, token)
            finally:
                timeout_db.close()

    import asyncio
    asyncio.create_task(timeout_start())
    if all_connected_ready(room_id, room.current_song_id):
        await start_pending_play(room_id, db, token)


@app.websocket("/ws/rooms/{code}")
async def websocket_room(websocket: WebSocket, code: str):
    guest_id = (websocket.query_params.get("guest_id") or "").strip()
    db = SessionLocal()
    room = None
    try:
        if not guest_id or len(guest_id) > 80:
            await websocket.close(code=1008)
            return
        user = db.query(User).filter_by(guest_id=guest_id).first()
        if not user:
            user = User(guest_id=guest_id, display_name=f"Listener {secrets.token_hex(3).upper()}")
            db.add(user)
            db.commit()
            db.refresh(user)
        room = db.query(Room).filter_by(code=code.upper()).first()
        if not room:
            await websocket.close(code=1008)
            return
        member = db.query(RoomMember).filter_by(room_id=room.id, user_id=user.id, status="ACCEPTED").first()
        if not member:
            member = RoomMember(room_id=room.id, user_id=user.id, status="ACCEPTED")
            db.add(member)
            db.commit()

        await manager.connect(room.id, websocket, user.id)
        await websocket.send_json({"type": "STATE", **room_payload(db, room)})

        while True:
            data = await websocket.receive_json()
            action = str(data.get("action", "")).upper()
            db.expire_all()
            room = db.query(Room).filter_by(id=room.id).first()
            if not room:
                await websocket.close(code=1000)
                return

            if action == "CLOCK_SYNC":
                await websocket.send_json({"type": "CLOCK_SYNC", "client_time": data.get("client_time"), "server_time": time.time()})
                continue

            if action == "AUDIO_READY":
                try:
                    ready_song_id = int(data.get("song_id"))
                except (TypeError, ValueError):
                    ready_song_id = 0
                manager.ready.setdefault(room.id, {})[user.id] = ready_song_id
                pending = manager.pending_play.get(room.id)
                if pending and pending.get("song_id") == ready_song_id and all_connected_ready(room.id, ready_song_id):
                    await start_pending_play(room.id, db, pending.get("token"))
                continue

            admin_actions = {
                "PLAY", "PAUSE", "SEEK", "NEXT", "PREVIOUS", "SET_SONG", "QUEUE_ADD",
                "QUEUE_REMOVE", "QUEUE_MOVE", "QUEUE_CLEAR", "QUEUE_PLAY", "SONG_ENDED", "SET_RATE", "SET_REPEAT", "SET_SHUFFLE", "SET_LOOP_A", "SET_LOOP_B", "CLEAR_LOOP"
            }
            if action in admin_actions and room.admin_id != user.id:
                await websocket.send_json({"type": "ERROR", "message": "Only the admin can control the room"})
                continue

            now = datetime.now(timezone.utc)

            if action == "PLAY":
                if not room.current_song_id:
                    await websocket.send_json({"type": "ERROR", "message": "Choose a song first"})
                    continue
                position = max(0.0, float(data.get("position", current_position(room))))
                await prepare_play(room.id, db, position)
                continue

            elif action == "PAUSE":
                room.position = max(0.0, float(data.get("position", current_position(room))))
                room.is_playing = False
                room.state_updated_at = now

            elif action == "SEEK":
                try:
                    requested_position = float(data.get("position", 0))
                except (TypeError, ValueError):
                    requested_position = 0.0
                if not math.isfinite(requested_position):
                    requested_position = 0.0
                room.position = max(0.0, requested_position)
                # Re-anchor a playing room slightly in the future so every client
                # receives the seek before the new position begins.
                room.state_updated_at = (now + timedelta(milliseconds=SYNC_LEAD_MS)) if room.is_playing else now

            elif action == "SET_RATE":
                rate = float(data.get("playback_rate", 1.0))
                if not math.isfinite(rate): rate = 1.0
                rate = max(0.5, min(2.0, rate))
                room.position = current_position(room, now.timestamp())
                room.playback_rate = rate
                room.state_updated_at = now + timedelta(milliseconds=SYNC_LEAD_MS) if room.is_playing else now

            elif action == "SET_REPEAT":
                # Preserve the exact current playback position before changing
                # metadata/state. Updating state_updated_at without first
                # snapshotting the live position would make the next state
                # calculation jump back to the last stored base position.
                room.position = current_position(room, now.timestamp())
                mode = str(data.get("repeat_mode", "off")).lower()
                if mode not in {"off", "one", "all"}: mode = "off"
                room.repeat_mode = mode
                room.state_updated_at = now

            elif action == "SET_SHUFFLE":
                room.position = current_position(room, now.timestamp())
                room.shuffle = bool(data.get("shuffle", False))
                room.state_updated_at = now

            elif action == "SET_LOOP_A":
                room.position = current_position(room, now.timestamp())
                room.loop_start = max(0.0, float(data.get("loop_start", room.position)))
                if room.loop_end is not None and room.loop_end <= room.loop_start:
                    room.loop_end = None
                room.state_updated_at = now

            elif action == "SET_LOOP_B":
                room.position = current_position(room, now.timestamp())
                b = max(0.0, float(data.get("loop_end", room.position)))
                if room.loop_start is None or b <= room.loop_start:
                    await websocket.send_json({"type":"ERROR","message":"Loop B must be after Loop A"})
                    continue
                room.loop_end = b
                room.state_updated_at = now

            elif action == "CLEAR_LOOP":
                room.position = current_position(room, now.timestamp())
                room.loop_start = None
                room.loop_end = None
                room.state_updated_at = now

            elif action == "SET_SONG":
                song_id = int(data.get("song_id"))
                song = db.get(Song, song_id)
                if not song or song.owner_id != user.id:
                    await websocket.send_json({"type": "ERROR", "message": "You can only use songs from your library"})
                    continue
                queue_item = db.query(QueueItem).filter_by(room_id=room.id, song_id=song.id).first()
                if not queue_item:
                    queue_item = QueueItem(room_id=room.id, song_id=song.id, position=0, added_by=user.id)
                    db.add(queue_item)
                    db.flush()
                    renumber_queue(db, room.id)
                set_current_from_queue(db, room, queue_item, playing=False)

            elif action == "QUEUE_ADD":
                song = db.get(Song, int(data.get("song_id")))
                if not song or song.owner_id != user.id:
                    await websocket.send_json({"type": "ERROR", "message": "You can only queue songs from your library"})
                    continue
                exists = db.query(QueueItem).filter_by(room_id=room.id, song_id=song.id).first()
                if not exists:
                    max_pos = db.query(QueueItem).filter_by(room_id=room.id).count()
                    db.add(QueueItem(room_id=room.id, song_id=song.id, position=max_pos, added_by=user.id))
                    db.flush()
                if not room.current_song_id:
                    first = db.query(QueueItem).filter_by(room_id=room.id).order_by(QueueItem.position.asc()).first()
                    if first:
                        set_current_from_queue(db, room, first, playing=False)

            elif action == "QUEUE_REMOVE":
                item = db.query(QueueItem).filter_by(room_id=room.id, id=int(data.get("queue_id"))).first()
                if not item:
                    continue
                was_current = room.current_song_id == item.song_id
                db.delete(item)
                db.flush()
                renumber_queue(db, room.id)
                if was_current:
                    next_item = db.query(QueueItem).filter_by(room_id=room.id).order_by(QueueItem.position.asc()).first()
                    if next_item:
                        set_current_from_queue(db, room, next_item, playing=False)
                    else:
                        room.current_song_id = None
                        room.position = 0
                        room.is_playing = False
                        room.state_updated_at = now

            elif action == "QUEUE_MOVE":
                item = db.query(QueueItem).filter_by(room_id=room.id, id=int(data.get("queue_id"))).first()
                direction = str(data.get("direction", "")).lower()
                if item and direction in {"up", "down"}:
                    items = renumber_queue(db, room.id)
                    idx = next((i for i, x in enumerate(items) if x.id == item.id), None)
                    target = idx - 1 if direction == "up" else idx + 1
                    if idx is not None and 0 <= target < len(items):
                        items[idx].position, items[target].position = items[target].position, items[idx].position
                        renumber_queue(db, room.id)

            elif action == "QUEUE_CLEAR":
                db.query(QueueItem).filter_by(room_id=room.id).delete()
                room.current_song_id = None
                room.position = 0
                room.is_playing = False
                room.state_updated_at = now

            elif action == "QUEUE_PLAY":
                item = db.query(QueueItem).filter_by(room_id=room.id, id=int(data.get("queue_id"))).first()
                if item:
                    set_current_from_queue(db, room, item, playing=False)
                    db.commit()
                    await manager.broadcast(room.id, {"type": "STATE", **room_payload(db, room)})
                    continue

            elif action in {"NEXT", "SONG_ENDED"}:
                items = renumber_queue(db, room.id)
                if not items:
                    room.is_playing = False; room.position = 0; room.current_song_id = None; room.state_updated_at = now
                elif action == "SONG_ENDED" and room.loop_start is not None and room.loop_end is not None:
                    room.position = room.loop_start
                    room.is_playing = True
                    room.state_updated_at = now
                elif action == "SONG_ENDED" and room.repeat_mode == "one":
                    room.position = 0
                    room.is_playing = True
                    room.state_updated_at = now
                else:
                    current_idx = next((i for i, x in enumerate(items) if x.song_id == room.current_song_id), -1)
                    if room.shuffle and len(items) > 1:
                        choices = [x for x in items if x.song_id != room.current_song_id]
                        next_item = secrets.choice(choices)
                    else:
                        next_item = items[current_idx + 1] if current_idx >= 0 and current_idx + 1 < len(items) else None
                        if next_item is None and room.repeat_mode == "all": next_item = items[0]
                    if next_item:
                        set_current_from_queue(db, room, next_item, playing=True)
                    else:
                        room.is_playing = False; room.position = 0; room.state_updated_at = now

            elif action == "PREVIOUS":
                items = renumber_queue(db, room.id)
                if items:
                    current_idx = next((i for i, x in enumerate(items) if x.song_id == room.current_song_id), 0)
                    target = max(0, current_idx - 1)
                    set_current_from_queue(db, room, items[target], playing=True)

            elif action == "SYNC_REQUEST":
                await websocket.send_json({"type": "STATE", **room_payload(db, room)})
                continue

            else:
                continue

            db.commit()
            db.refresh(room)
            await manager.broadcast(room.id, {"type": "STATE", **room_payload(db, room)})

    except WebSocketDisconnect:
        pass
    except Exception:
        try:
            await websocket.close(code=1011)
        except Exception:
            pass
    finally:
        if room:
            manager.disconnect(room.id, websocket)
        db.close()
