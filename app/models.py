from datetime import datetime,timezone
from sqlalchemy import Boolean,DateTime,Integer,String,Text
from sqlalchemy.orm import Mapped,mapped_column
from app.db import Base
class Setting(Base):
 __tablename__="settings"
 key:Mapped[str]=mapped_column(String(80),primary_key=True)
 value:Mapped[str]=mapped_column(Text,default="")
class Message(Base):
 __tablename__="messages"
 id:Mapped[int]=mapped_column(Integer,primary_key=True)
 user_id:Mapped[str]=mapped_column(String(160),index=True)
 direction:Mapped[str]=mapped_column(String(12))
 text:Mapped[str]=mapped_column(Text)
 created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=lambda:datetime.now(timezone.utc))
 handed_off:Mapped[bool]=mapped_column(Boolean,default=False)

class MediaAsset(Base):
 __tablename__="media_assets"
 id:Mapped[int]=mapped_column(Integer,primary_key=True)
 user_id:Mapped[str]=mapped_column(String(160),index=True)
 media_type:Mapped[str]=mapped_column(String(20))
 media_url:Mapped[str]=mapped_column(Text)
 mime_type:Mapped[str]=mapped_column(String(120),default="application/octet-stream")
 analysis:Mapped[str]=mapped_column(Text,default="")
 created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=lambda:datetime.now(timezone.utc))
