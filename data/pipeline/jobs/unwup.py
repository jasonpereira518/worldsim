"""UN DESA World Urbanization Prospects 2025: the population of every city of 50,000 or more (Degree of Urbanisation)."""
import io

from . import prov

YEAR = 2025
AS_OF = '2025-07-01'  # the file's populations are at mid-year
CITIES = {
    'id': 'un_wup_cities',
    'name': 'World Urbanization Prospects 2025, File 21: population of cities of 50,000 or more',
    'source': 'UN DESA Population Division, World Urbanization Prospects: The 2025 Revision',
    'url': 'https://population.un.org/wup/assets/Download/Cities/WUP2025-F21-DEGURBA-Cities_Pop.xlsx',
    'license': 'CC BY 3.0 IGO',
    'confidence': 'high',
    'fields': ['city_code', 'iso3', 'name', 'capital', 'lat/lon (population-weighted centroid)', 'year', 'population'],
    'used_for': 'City populations for persona placement and quake exposure, matched to the map places by country and distance',
    'max_age_days': 1825,
    'note': 'Cities as defined by the Degree of Urbanisation: contiguous 1 km² cells of at least 1,500 people per km² that '
            'together hold 50,000 people or more, from GHSL population grids. The file runs 1975-2050; 2025 is used.',
}


def _rows(data: bytes) -> list[list]:
    """The 'Data' sheet as [city_code, iso3, name, capital, lat, lon, population in thousands] for YEAR."""
    import openpyxl
    ws = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)['Data']
    it = ws.iter_rows(values_only=True)
    col = {str(h): i for i, h in enumerate(next(it))}
    keys = ['City_Code', 'ISO3_Code', 'City_Name', 'Capital', 'PWCent_Latitude', 'PWCent_Longitude', str(YEAR)]
    return [[r[col[k]] for k in keys] for r in it if r[col['ISO3_Code']] and r[col[str(YEAR)]] is not None]


def run(fetch, ctx: dict) -> dict:
    data = fetch.json(CITIES['url'], decode=_rows)
    p = prov(CITIES, AS_OF, fetch.retrieved)
    rows = [{'city_code': int(code), 'iso3': iso3, 'name': str(name), 'capital': bool(cap), 'lat': float(lat), 'lon': float(lon),
             'year': YEAR, 'population': float(pop) * 1000, **p} for code, iso3, name, cap, lat, lon, pop in data]
    return {'tables': {'city_populations': rows}, 'as_of': AS_OF}
