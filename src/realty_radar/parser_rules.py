PARSER_TEXT_FIELDS = frozenset(
    {
        "title",
        "url",
        "city",
        "district",
        "address",
        "deal_type",
        "property_type",
        "seller_type",
    }
)
PARSER_INTEGER_FIELDS = frozenset(
    {
        "price",
        "rooms",
        "floor",
        "floors_total",
        "year_built",
        "transit_minutes",
    }
)
PARSER_FLOAT_FIELDS = frozenset(
    {
        "area",
        "living_area",
        "kitchen_area",
        "latitude",
        "longitude",
    }
)
PARSER_FIELDS = PARSER_TEXT_FIELDS | PARSER_INTEGER_FIELDS | PARSER_FLOAT_FIELDS
MAX_PARSER_PATTERN_LENGTH = 500
