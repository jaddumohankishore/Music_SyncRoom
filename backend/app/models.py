from datetime import datetime, timezone
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Boolean, Float, UniqueConstraint
from sqlalchemy.orm import relationship
from .database import Base


def utcnow():
    return datetime.now(timezone.utc)


class User(Base):
    """Anonymous browser identity. No email, username, password, or login."""
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    guest_id = Column(String(80), unique=True, nullable=False, index=True)
    display_name = Column(String(50), nullable=False)
    created_at = Column(DateTime, default=utcnow, nullable=False)
    songs = relationship("Song", back_populates="owner", cascade="all, delete-orphan")


class Room(Base):
    __tablename__ = "rooms"
    id = Column(Integer, primary_key=True)
    code = Column(String(6), unique=True, nullable=False, index=True)
    name = Column(String(100), nullable=False)
    admin_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    is_playing = Column(Boolean, default=False, nullable=False)
    current_song_id = Column(Integer, ForeignKey("songs.id"), nullable=True)
    position = Column(Float, default=0.0, nullable=False)
    playback_rate = Column(Float, default=1.0, nullable=False)
    repeat_mode = Column(String(20), default="off", nullable=False)
    shuffle = Column(Boolean, default=False, nullable=False)
    loop_start = Column(Float, nullable=True)
    loop_end = Column(Float, nullable=True)
    state_updated_at = Column(DateTime, default=utcnow, nullable=False)
    created_at = Column(DateTime, default=utcnow, nullable=False)
    admin = relationship("User", foreign_keys=[admin_id])
    current_song = relationship("Song", foreign_keys=[current_song_id])
    queue_items = relationship("QueueItem", back_populates="room", cascade="all, delete-orphan", order_by="QueueItem.position")


class RoomMember(Base):
    __tablename__ = "room_members"
    id = Column(Integer, primary_key=True)
    room_id = Column(Integer, ForeignKey("rooms.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    status = Column(String(20), nullable=False, default="ACCEPTED")
    joined_at = Column(DateTime, default=utcnow, nullable=False)
    __table_args__ = (UniqueConstraint("room_id", "user_id", name="uq_room_user"),)
    room = relationship("Room")
    user = relationship("User")


class Song(Base):
    __tablename__ = "songs"
    id = Column(Integer, primary_key=True)
    owner_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    title = Column(String(255), nullable=False)
    artist = Column(String(255), nullable=True)
    original_filename = Column(String(255), nullable=False)
    file_path = Column(String(500), nullable=False)
    created_at = Column(DateTime, default=utcnow, nullable=False)
    owner = relationship("User", back_populates="songs")


class QueueRequest(Base):
    __tablename__ = "queue_requests"
    id = Column(Integer, primary_key=True)
    room_id = Column(Integer, ForeignKey("rooms.id", ondelete="CASCADE"), nullable=False)
    song_id = Column(Integer, ForeignKey("songs.id", ondelete="CASCADE"), nullable=False)
    requester_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    status = Column(String(20), nullable=False, default="PENDING")
    created_at = Column(DateTime, default=utcnow, nullable=False)
    room = relationship("Room")
    song = relationship("Song")
    requester = relationship("User", foreign_keys=[requester_id])


class QueueItem(Base):
    __tablename__ = "queue_items"
    id = Column(Integer, primary_key=True)
    room_id = Column(Integer, ForeignKey("rooms.id", ondelete="CASCADE"), nullable=False)
    song_id = Column(Integer, ForeignKey("songs.id", ondelete="CASCADE"), nullable=False)
    position = Column(Integer, nullable=False)
    added_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=utcnow, nullable=False)
    __table_args__ = (UniqueConstraint("room_id", "song_id", name="uq_room_song_queue"),)
    room = relationship("Room", back_populates="queue_items")
    song = relationship("Song")
    adder = relationship("User", foreign_keys=[added_by])
