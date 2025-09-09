from sqlalchemy import Column, Integer, String, DateTime, func, Index, UniqueConstraint
from database import Base

class Track(Base):
    __tablename__ = "tracks"

    id = Column(Integer, primary_key=True, index=True)
    spotify_id = Column(String, unique=True, index=True, nullable=False)
    title = Column(String, nullable=False)
    artist = Column(String, nullable=False)
    album = Column(String, nullable=True)
    telegram_file_id = Column(String, nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)

    def __repr__(self):
        return f"<Track(title='{self.title}', spotify_id='{self.spotify_id}')>"


class CollectionItem(Base):
    __tablename__ = "collection_items"

    id = Column(Integer, primary_key=True, index=True)
    # album or playlist
    collection_type = Column(String, index=True, nullable=False)
    # Spotify album ID or playlist ID if available; otherwise a normalized key
    collection_id = Column(String, index=True, nullable=False)
    title = Column(String, nullable=False)
    artist = Column(String, nullable=True)
    telegram_file_id = Column(String, nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)

    def __repr__(self):
        return f"<CollectionItem(type='{self.collection_type}', id='{self.collection_id}', title='{self.title}')>"

Index('idx_collection', CollectionItem.collection_type, CollectionItem.collection_id)
UniqueConstraint('collection_type', 'collection_id', 'telegram_file_id', name='uq_collection_item')
