"""Realistic fake data for mocks, from a schema's format, constraints and field name.
No dependencies; a seeded random.Random makes output repeatable."""

import random
import re
import string
import uuid
from datetime import datetime, timedelta, timezone

_FIRST = ["Andi", "Budi", "Citra", "Dewi", "Eka", "Fajar", "Gita", "Hana", "Indra", "Joko",
          "Maya", "Nina", "Olivia", "Putri", "Rizky", "Sari", "Tono", "Wulan", "Yusuf", "Zahra"]
_LAST = ["Pratama", "Santoso", "Wijaya", "Kusuma", "Hidayat", "Saputra", "Lestari",
         "Nugroho", "Rahman", "Siregar", "Halim", "Gunawan"]
_CITIES = ["Jakarta", "Bandung", "Surabaya", "Medan", "Yogyakarta", "Semarang", "Makassar",
           "Denpasar", "Palembang", "Malang"]
_STREETS = ["Jl. Sudirman", "Jl. Thamrin", "Jl. Gatot Subroto", "Jl. Diponegoro",
            "Jl. Merdeka", "Jl. Asia Afrika", "Jl. Pahlawan"]
_COMPANIES = ["PT Maju Jaya", "PT Sinar Abadi", "CV Karya Mandiri", "PT Nusantara Digital",
              "PT Teknologi Cemerlang"]
_WORDS = ["alpha", "nova", "orbit", "pixel", "delta", "lumen", "prime", "vertex", "zen",
          "echo", "spark", "atlas", "nimbus", "quartz"]
_DOMAINS = ["example.com", "mail.test", "contoh.id"]
_STATUSES = ["active", "pending", "inactive"]
_COLORS = ["red", "green", "blue", "black", "white", "orange"]
_EPOCH = datetime(2025, 1, 1, tzinfo=timezone.utc)


def _norm(name: str) -> str:
    """'firstName' / 'first-name' / 'FIRST_NAME' -> 'first_name'."""
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name or "")
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


class Faker:
    def __init__(self, seed=None):
        self.r = random.Random(seed)

    # primitives
    def first(self):
        return self.r.choice(_FIRST)

    def last(self):
        return self.r.choice(_LAST)

    def full(self):
        return f"{self.first()} {self.last()}"

    def email(self):
        return f"{self.first().lower()}.{self.last().lower()}{self.r.randint(1, 99)}@{self.r.choice(_DOMAINS)}"

    def dt(self):
        return _EPOCH + timedelta(seconds=self.r.randint(0, 365 * 24 * 3600))

    def uuid(self):
        return str(uuid.UUID(int=self.r.getrandbits(128), version=4))

    def sentence(self, words=6):
        text = " ".join(self.r.choice(_WORDS) for _ in range(words))
        return text.capitalize() + "."

    # string by format / name
    def string(self, schema: dict, name: str) -> str:
        fmt = schema.get("format", "")
        n = _norm(name)
        by_format = {
            "email": self.email,
            "uuid": self.uuid,
            "date-time": lambda: self.dt().strftime("%Y-%m-%dT%H:%M:%SZ"),
            "date": lambda: self.dt().strftime("%Y-%m-%d"),
            "time": lambda: self.dt().strftime("%H:%M:%S"),
            "uri": lambda: f"https://{self.r.choice(_DOMAINS)}/{self.r.choice(_WORDS)}",
            "url": lambda: f"https://{self.r.choice(_DOMAINS)}/{self.r.choice(_WORDS)}",
            "hostname": lambda: f"{self.r.choice(_WORDS)}.{self.r.choice(_DOMAINS)}",
            "ipv4": lambda: ".".join(str(self.r.randint(1, 254)) for _ in range(4)),
            "ipv6": lambda: ":".join(f"{self.r.getrandbits(16):x}" for _ in range(8)),
            "password": lambda: "".join(self.r.choice(string.ascii_letters + string.digits)
                                        for _ in range(12)),
            "byte": lambda: "aGVsbG8gd29ybGQ=",
            "binary": lambda: "<binary>",
            "phone": lambda: f"+62 8{self.r.randint(10, 99)}-{self.r.randint(1000, 9999)}-{self.r.randint(1000, 9999)}",
        }
        if fmt in by_format:
            return by_format[fmt]()
        rules = [
            (("email", "mail"), self.email),
            (("uuid", "guid"), self.uuid),
            (("first_name", "firstname", "given_name"), self.first),
            (("last_name", "lastname", "surname", "family_name"), self.last),
            (("full_name", "fullname", "display_name", "name", "author", "owner",
              "customer_name", "contact_name"), self.full),
            (("username", "user_name", "login", "handle"),
             lambda: f"{self.first().lower()}{self.r.randint(1, 999)}"),
            (("phone", "mobile", "telephone", "phone_number", "whatsapp"), by_format["phone"]),
            (("city",), lambda: self.r.choice(_CITIES)),
            (("country",), lambda: "Indonesia"),
            (("country_code",), lambda: "ID"),
            (("currency",), lambda: "IDR"),
            (("street", "address", "address_line", "address1"),
             lambda: f"{self.r.choice(_STREETS)} No. {self.r.randint(1, 200)}"),
            (("zip", "zipcode", "zip_code", "postal_code", "postcode"),
             lambda: str(self.r.randint(10000, 99999))),
            (("company", "company_name", "organization", "organisation"),
             lambda: self.r.choice(_COMPANIES)),
            (("url", "website", "link", "homepage", "href"), by_format["uri"]),
            (("avatar", "avatar_url", "image", "image_url", "photo", "photo_url", "picture", "thumbnail", "logo"),
             lambda: f"https://picsum.photos/seed/{self.r.randint(1, 999)}/200"),
            (("color", "colour"), lambda: self.r.choice(_COLORS)),
            (("ip", "ip_address"), by_format["ipv4"]),
            (("token", "access_token", "refresh_token", "api_key", "secret"),
             lambda: "".join(self.r.choice(string.ascii_letters + string.digits) for _ in range(32))),
            (("password",), by_format["password"]),
            (("status", "state"), lambda: self.r.choice(_STATUSES)),
            (("title", "subject", "headline"), lambda: self.sentence(3)[:-1]),
            (("description", "summary", "bio", "content", "body", "message", "comment", "note",
              "notes", "text"), lambda: self.sentence(8)),
            (("slug",), lambda: f"{self.r.choice(_WORDS)}-{self.r.choice(_WORDS)}"),
            (("sku", "code"), lambda: f"{self.r.choice(_WORDS)[:3].upper()}-{self.r.randint(1000, 9999)}"),
            (("id",), self.uuid),
        ]
        for keys, fn in rules:
            if n in keys:
                return fn()
        if n.endswith(("_at", "_date", "_time", "_on")) or n in ("date", "timestamp", "time"):
            return by_format["date-time"]()
        if n.endswith("_id"):
            return self.uuid()
        if n.endswith(("_url", "_link")):
            return by_format["uri"]()
        if n.endswith("_email"):
            return self.email()
        if n.endswith("_name"):
            return self.full()
        return self.r.choice(_WORDS)

    def integer(self, schema: dict, name: str) -> int:
        n = _norm(name)
        lo, hi = schema.get("minimum"), schema.get("maximum")
        if schema.get("exclusiveMinimum") is True and lo is not None:
            lo += 1
        if schema.get("exclusiveMaximum") is True and hi is not None:
            hi -= 1
        if lo is None and hi is None:
            if n == "age":
                lo, hi = 18, 70
            elif n in ("year",):
                lo, hi = 2000, 2026
            elif n in ("page",):
                lo, hi = 1, 10
            elif n in ("count", "total", "quantity", "qty", "stock", "limit", "size"):
                lo, hi = 1, 100
            elif n in ("price", "amount", "total_price", "balance", "salary"):
                lo, hi = 10_000, 1_000_000
            elif n == "id" or n.endswith("_id"):
                lo, hi = 1, 10_000
            else:
                lo, hi = 1, 1000
        lo = int(lo if lo is not None else min(0, int(hi)))
        hi = int(hi if hi is not None else lo + 1000)
        value = self.r.randint(lo, max(lo, hi))
        step = schema.get("multipleOf")
        if isinstance(step, int) and step > 0:
            value = max(lo, value - value % step)
        return value

    def number(self, schema: dict, name: str) -> float:
        n = _norm(name)
        lo, hi = schema.get("minimum"), schema.get("maximum")
        if lo is None and hi is None:
            if n in ("lat", "latitude"):
                lo, hi = -11.0, 6.0
            elif n in ("lng", "lon", "longitude"):
                lo, hi = 95.0, 141.0
            elif n in ("rating", "score"):
                lo, hi = 1.0, 5.0
            elif n in ("price", "amount", "balance", "total"):
                lo, hi = 10_000.0, 1_000_000.0
        lo = float(lo if lo is not None else 0.0)
        hi = float(hi if hi is not None else lo + 1000.0)
        return round(self.r.uniform(lo, max(lo, hi)), 2)

    def from_pattern(self, pattern: str):
        """Tiny generator for simple regexes (literals, \\d \\w, [classes], {n,m} + * ?).
        Returns None when the pattern is beyond it."""
        p = pattern.strip("^$")
        out, i = [], 0
        try:
            while i < len(p):
                c = p[i]
                if c == "\\" and i + 1 < len(p):
                    nxt = p[i + 1]
                    pool = {"d": string.digits, "w": string.ascii_letters + string.digits,
                            "s": " "}.get(nxt, nxt)
                    i += 2
                elif c == "[":
                    end = p.index("]", i)
                    body, pool, j = p[i + 1:end], "", 0
                    if body.startswith("^"):
                        return None
                    while j < len(body):
                        if j + 2 < len(body) and body[j + 1] == "-":
                            pool += "".join(chr(x) for x in range(ord(body[j]), ord(body[j + 2]) + 1))
                            j += 3
                        elif body[j] == "\\" and j + 1 < len(body):
                            pool += {"d": string.digits, "w": string.ascii_letters}.get(body[j + 1], body[j + 1])
                            j += 2
                        else:
                            pool += body[j]
                            j += 1
                    i = end + 1
                elif c in "().|":
                    return None
                else:
                    pool, i = c, i + 1
                lo = hi = 1
                if i < len(p) and p[i] in "+*?{":
                    if p[i] == "{":
                        end = p.index("}", i)
                        a, _, b = p[i + 1:end].partition(",")
                        lo = int(a)
                        hi = int(b) if b else (lo if "," not in p[i + 1:end] else lo + 5)
                        i = end + 1
                    else:
                        lo, hi = {"+": (1, 5), "*": (0, 5), "?": (0, 1)}[p[i]]
                        i += 1
                out.append("".join(self.r.choice(pool) for _ in range(self.r.randint(lo, hi))))
        except (ValueError, IndexError):
            return None
        text = "".join(out)
        try:
            return text if re.fullmatch(pattern, text) or re.search(pattern, text) else None
        except re.error:
            return None


def generate(spec: dict, schema, faker: Faker, name: str = "", depth: int = 0, _seen=()):
    """Fake value for schema; explicit example/default/enum still win."""
    from .check import resolve
    if not isinstance(schema, dict) or depth > 8:
        return None
    if "$ref" in schema:
        ref = schema["$ref"]
        if ref in _seen:
            return None
        return generate(spec, resolve(spec, schema), faker, name, depth + 1, _seen + (ref,))
    if "example" in schema:
        return schema["example"]
    if schema.get("enum"):
        return faker.r.choice(schema["enum"])
    if "allOf" in schema:
        merged = {}
        for sub in schema["allOf"]:
            part = generate(spec, sub, faker, name, depth + 1, _seen)
            if isinstance(part, dict):
                merged.update(part)
            elif part is not None and not merged:
                return part
        return merged
    for key in ("oneOf", "anyOf"):
        if schema.get(key):
            return generate(spec, faker.r.choice(schema[key]), faker, name, depth + 1, _seen)
    if "default" in schema:
        return schema["default"]
    t = schema.get("type") or ("object" if "properties" in schema else None)
    if t == "object":
        obj = {k: generate(spec, v, faker, k, depth + 1, _seen)
               for k, v in schema.get("properties", {}).items()}
        extra = schema.get("additionalProperties")
        if isinstance(extra, dict) and not obj:
            obj = {faker.r.choice(_WORDS): generate(spec, extra, faker, "", depth + 1, _seen)}
        return obj
    if t == "array":
        lo = schema.get("minItems", 1)
        hi = schema.get("maxItems", max(lo, 3))
        count = faker.r.randint(lo, max(lo, min(hi, lo + 3)))
        singular = name[:-1] if name.endswith("s") else name
        items = [generate(spec, schema.get("items", {}), faker, singular, depth + 1, _seen)
                 for _ in range(count)]
        if schema.get("uniqueItems"):
            seen, uniq = [], []
            for v in items:
                if v not in seen:
                    seen.append(v)
                    uniq.append(v)
            items = uniq
        return items
    if t == "integer":
        return faker.integer(schema, name)
    if t == "number":
        return faker.number(schema, name)
    if t == "boolean":
        return faker.r.random() < 0.5
    if t == "string":
        if schema.get("pattern"):
            hit = faker.from_pattern(schema["pattern"])
            if hit is not None:
                return hit
        value = faker.string(schema, name)
        lo, hi = schema.get("minLength", 0), schema.get("maxLength")
        if hi is not None and len(value) > hi:
            value = value[:hi]
        while len(value) < lo:
            value += faker.r.choice(string.ascii_lowercase)
        return value
    return None
