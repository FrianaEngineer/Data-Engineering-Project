# The cities a patient can live in, by region: the pick list on the entry form, and what maintenance/add_city.py gives
# the days saved
# before city was recorded. The cities are real places; which patient lives where is made up (all data here is synthetic).
CITIES = {
    'Northeast': ['Boston', 'New York', 'Philadelphia', 'Pittsburgh', 'Buffalo', 'Hartford', 'Providence', 'Newark'],
    'South': ['Atlanta', 'Houston', 'Miami', 'Nashville', 'Charlotte', 'Dallas', 'New Orleans', 'Richmond'],
    'Midwest': ['Chicago', 'Detroit', 'Cleveland', 'Milwaukee', 'Minneapolis', 'St. Louis', 'Columbus', 'Omaha'],
    'West': ['Denver', 'Seattle', 'Portland', 'Phoenix', 'San Diego', 'Sacramento', 'Las Vegas', 'Salt Lake City'],
}
ALL_CITIES = sorted(c for cities in CITIES.values() for c in cities)


def made_up_city(patient_id, region):
    """The same city every time for the same patient and region. Blank without a patient number or a known region."""
    digits = ''.join(c for c in str(patient_id or '') if c.isdigit())
    cities = CITIES.get(str(region or '').strip())
    return cities[int(digits) % len(cities)] if digits and cities else ''
