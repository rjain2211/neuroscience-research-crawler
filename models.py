import dataclasses
from typing import List, Optional
from datetime import datetime

@dataclasses.dataclass
class Paper:
    id: str
    title: str
    authors: List[str]
    abstract: str
    source: str
    url: str
    published_date: datetime
    keywords: List[str]
    doi: Optional[str] = None

    def to_dict(self):
        return {
            "id": self.id,
            "title": self.title,
            "authors": self.authors,
            "abstract": self.abstract,
            "source": self.source,
            "url": self.url,
            "published_date": self.published_date.isoformat(),
            "keywords": self.keywords,
            "doi": self.doi,
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            id=data["id"],
            title=data["title"],
            authors=data["authors"],
            abstract=data["abstract"],
            source=data["source"],
            url=data["url"],
            published_date=datetime.fromisoformat(data["published_date"]),
            keywords=data["keywords"],
            doi=data.get("doi"),
        )
