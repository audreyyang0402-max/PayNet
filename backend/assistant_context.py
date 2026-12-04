"""Bounded, untrusted public-catalogue context carried by the chat widget."""
import json
import re


def encode_context(topic, target, merchant=None):
    value = json.dumps({'v': 1, 'topic': topic, 'target': target, 'merchant': merchant}, ensure_ascii=False)
    return value if len(value) <= 300 else None


def decode_context(value):
    if not value or len(value) > 300:
        return None
    try:
        data = json.loads(value)
        if (not isinstance(data, dict) or set(data) != {'v', 'topic', 'target', 'merchant'}
                or data['v'] != 1 or data['topic'] not in ('merchant', 'dish')
                or not isinstance(data['target'], str) or not 0 < len(data['target']) <= 120
                or (data['merchant'] is not None and
                    (not isinstance(data['merchant'], str) or len(data['merchant']) > 120))):
            return None
        return data
    except (ValueError, TypeError):
        return None


def is_reference(message):
    return bool(re.search(r'\b(it|there|that stall|that shop|this dish|that dish|this one|that one)\b|'
                          r'那里|那裡|这家|這家|这道|這道|它|这份|這份|\b(di sana|kedai itu|makanan itu)\b', message, re.I))
