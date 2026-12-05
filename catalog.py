"""Каталог объектов базы отдыха.

Позже этот список легко перенести в SQLite / PostgreSQL или Google Таблицы.
"""

from typing import TypedDict


class CatalogItem(TypedDict):
    id: str
    category: str
    title: str
    subtitle: str
    price: int
    unit: str
    guests: str
    badge: str
    accent: str
    features: list[str]


CATALOG: list[CatalogItem] = [
    {
        "id": "aframe",
        "category": "Домики",
        "title": "Домик A-Frame у леса",
        "subtitle": "Панорамные окна, терраса и мангальная зона",
        "price": 7500,
        "unit": "сут.",
        "guests": "до 4 гостей",
        "badge": "Хит",
        "accent": "linear-gradient(135deg, #2d5a3c 0%, #528265 100%)",
        "features": ["Wi-Fi", "Кухня", "Мангал", "Терраса"],
    },
    {
        "id": "lakehouse",
        "category": "Домики",
        "title": "Коттедж у озера",
        "subtitle": "Две спальни, камин и собственный выход к пирсу",
        "price": 12000,
        "unit": "сут.",
        "guests": "до 6 гостей",
        "badge": "Премиум",
        "accent": "linear-gradient(135deg, #1f4e5f 0%, #3b7a8c 100%)",
        "features": ["Камин", "2 спальни", "Пирс", "Парковка"],
    },
    {
        "id": "gazebo",
        "category": "Беседки",
        "title": "Тёплая беседка с грилем",
        "subtitle": "Закрытая беседка для компании на весь день",
        "price": 3500,
        "unit": "день",
        "guests": "до 10 гостей",
        "badge": "Уют",
        "accent": "linear-gradient(135deg, #7c4d2b 0%, #b07346 100%)",
        "features": ["Мангал", "Решётка", "Свет и розетки"],
    },
    {
        "id": "banya",
        "category": "Баня",
        "title": "Русская баня на дровах + чан",
        "subtitle": "Парная на берёзовых дровах и горячий сибирский чан",
        "price": 2500,
        "unit": "час",
        "guests": "до 6 гостей",
        "badge": "Новинка",
        "accent": "linear-gradient(135deg, #5c3a21 0%, #8f5c38 100%)",
        "features": ["Веники", "Чан", "Комната отдыха"],
    },
]

CATALOG_BY_ID: dict[str, CatalogItem] = {item["id"]: item for item in CATALOG}
