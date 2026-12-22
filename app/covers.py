"""Picks the cover photo of a trip from the cities of its route.

The photos are in static/img/cities, one file per city, named after the city
in lower case without accents (new-york-city.webp). A trip shows its first
stop that has a photo; other trips show the view from an aeroplane window.
To add a city, add its photo to the folder.
"""

import re
import unicodedata
from pathlib import Path

FOLDER = Path(__file__).parent / "static" / "img" / "cities"
DEFAULT = "default"
PHOTOS = {f.stem for f in FOLDER.glob("*.webp")}

# Other spellings, and places whose sight is the one on a photo.
SAME = {
    "new-york": "new-york-city", "nyc": "new-york-city", "roma": "rome", "londra": "london",
    "atina": "athens", "venedik": "venice", "venezia": "venice", "viyana": "vienna", "wien": "vienna",
    "prag": "prague", "praha": "prague", "lizbon": "lisbon", "lisboa": "lisbon", "floransa": "florence",
    "firenze": "florence", "barselona": "barcelona", "kopenhag": "copenhagen", "budapeste": "budapest",
    "sevilla": "seville", "zurih": "zurich", "edinburg": "edinburgh", "urgup": "goreme",
    "cappadocia": "goreme", "kapadokya": "goreme", "nevsehir": "goreme", "uludag": "bursa",
}


def slug(city):
    """'Göreme' -> 'goreme', 'New York City' -> 'new-york-city'."""
    plain = unicodedata.normalize("NFKD", city.replace("ı", "i")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")


def cover_photo(cities):
    """Static path of the cover for the cities of a route, in route order."""
    for city in cities or ():
        name = slug(city)
        name = SAME.get(name, name)
        if name in PHOTOS:
            return f"img/cities/{name}.webp"
    return f"img/cities/{DEFAULT}.webp"
