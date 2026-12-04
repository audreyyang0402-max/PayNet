"""Validated search instructions, not model-generated menu facts."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field


class MenuSearch(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    intent: Literal['menu_search']
    language: Literal['en', 'ms', 'zh']
    terms: list[str] = Field(max_length=5)
    budget: float | None = Field(default=None, ge=0, le=10000)
    inclusive: bool = True
    dietary: list[Literal['vegan', 'vegetarian', 'halal', 'gluten-free']] = Field(default_factory=list, max_length=4)
    spice: Literal['spicy', 'non_spicy'] | None = None
    sort: Literal['price_asc', 'price_desc'] = 'price_asc'
    location: str | None = Field(default=None, max_length=100)
    merchant: str | None = Field(default=None, max_length=120)
    campus_scope: Literal['any', 'inside', 'outside'] = 'any'

    def query_text(self):
        # Existing search applies exact dietary metadata and active-store checks.
        parts = ['find', *self.terms, *self.dietary]
        if self.budget is not None:
            parts += ['up to' if self.inclusive else 'under', f'RM{self.budget:g}']
        if self.spice:
            parts.append('spicy' if self.spice == 'spicy' else 'non-spicy')
        parts.append('highest' if self.sort == 'price_desc' else 'lowest')
        return ' '.join(parts)


COPY = {
    'en': ('Matching available dishes:', 'No available dishes match these preferences.',
           'Which campus or location do you mean? Store locations are saved as text, so I cannot reliably classify every store as inside or outside campus.'),
    'ms': ('Hidangan tersedia yang sepadan:', 'Tiada hidangan tersedia yang memenuhi pilihan ini.',
           'Kampus atau lokasi mana? Lokasi kedai disimpan sebagai teks, jadi saya tidak dapat memastikan semua kedai berada di dalam atau di luar kampus.'),
    'zh': ('符合条件的现有餐点：', '目前没有符合这些条件的餐点。',
           '您指的是哪个校区或地点？店铺位置以文字保存，因此我无法准确判断所有店铺是在校内还是校外。'),
}
