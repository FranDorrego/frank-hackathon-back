"""Required data per claim type (doc 02). guardar_dato_caso validates against this."""

from __future__ import annotations

BOOL_TRUE = {"sim", "s", "yes", "y", "true", "1", "verdadeiro"}
BOOL_FALSE = {"não", "nao", "n", "no", "false", "0", "falso"}

CLAIM_TYPES = ["auto", "home", "health", "other"]

FIELDS: dict[str, dict] = {
    # common
    "data_hora": {"label": "Data e hora / Date and time", "kind": "text"},
    "local": {"label": "Local / Place", "kind": "text"},
    "descricao": {"label": "Descrição / Description", "kind": "text"},
    "danos": {"label": "Danos / Damage", "kind": "text"},
    "terceiros": {"label": "Terceiros envolvidos? / Third parties?", "kind": "bool"},
    "terceiros_dados": {"label": "Dados dos terceiros / Third-party details", "kind": "text"},
    "feridos": {"label": "Feridos? / Injured people?", "kind": "bool"},
    "contacto_preferido": {"label": "Contacto preferido / Preferred contact", "kind": "text"},
    # auto
    "matricula": {"label": "Matrícula / Plate", "kind": "text"},
    "condutor": {"label": "Condutor / Driver", "kind": "text"},
    "declaracao_amigavel": {"label": "Declaração amigável? / Accident report form?", "kind": "bool"},
    "autoridades": {"label": "Autoridades chamadas? / Police called?", "kind": "bool"},
    "veiculo_circula": {"label": "O veículo circula? / Can the car be driven?", "kind": "bool"},
    "fotos": {"label": "Fotos / Photos", "kind": "text"},
    # home
    "zona_afetada": {"label": "Zona afetada / Affected area", "kind": "text"},
    "causa_aparente": {"label": "Causa aparente / Apparent cause", "kind": "text"},
    "dano_parado": {"label": "O dano parou? / Damage stopped?", "kind": "bool"},
    "bens_danificados": {"label": "Bens danificados / Damaged items", "kind": "text"},
    # health
    "tipo_ato": {"label": "Tipo de ato médico / Type of medical act", "kind": "text"},
    "prestador": {"label": "Prestador / Provider", "kind": "text"},
    "data_ato": {"label": "Data do ato / Date of the act", "kind": "text"},
    "autorizacao_previa": {"label": "Requer autorização prévia? / Needs pre-authorisation?", "kind": "bool"},
    "documento_despesa": {"label": "Documento da despesa / Expense document", "kind": "text"},
}

COMMON = ["data_hora", "local", "descricao", "danos", "terceiros", "feridos", "contacto_preferido"]
REQUIRED: dict[str, list[str]] = {
    "auto": COMMON + ["matricula", "condutor", "declaracao_amigavel", "autoridades", "veiculo_circula", "fotos"],
    "home": COMMON + ["zona_afetada", "causa_aparente", "dano_parado", "bens_danificados", "fotos"],
    "health": ["descricao", "tipo_ato", "prestador", "data_ato", "autorizacao_previa", "documento_despesa", "contacto_preferido"],
    "other": ["descricao", "contacto_preferido"],
}

ALL_FIELD_NAMES = ["tipo_sinistro", *FIELDS.keys()]


def normalize(field: str, value: str):
    """Returns (normalized_value, error_message_or_None)."""
    value = (value or "").strip()
    if field == "tipo_sinistro":
        v = value.lower()
        aliases = {"automovel": "auto", "automóvel": "auto", "carro": "auto", "car": "auto",
                   "casa": "home", "habitação": "home", "habitacao": "home", "lar": "home",
                   "saude": "health", "saúde": "health"}
        v = aliases.get(v, v)
        if v not in CLAIM_TYPES:
            return None, f"tipo_sinistro must be one of {CLAIM_TYPES}"
        return v, None
    spec = FIELDS.get(field)
    if spec is None:
        return None, f"unknown field '{field}'. Valid fields: {ALL_FIELD_NAMES}"
    if not value:
        return None, "empty value"
    if spec["kind"] == "bool":
        v = value.lower().split()[0].strip(".,!")
        if v in BOOL_TRUE:
            return True, None
        if v in BOOL_FALSE:
            return False, None
        return None, f"'{field}' expects sim/não (yes/no); store details in a text field"
    if len(value) > 1500:
        return None, "value too long (max 1500 chars)"
    return value, None


def missing_fields(data: dict) -> list[str]:
    claim_type = data.get("tipo_sinistro")
    if not claim_type:
        return ["tipo_sinistro"]
    required = list(REQUIRED.get(claim_type, REQUIRED["other"]))
    if data.get("terceiros") is True and "terceiros" in required:
        required.insert(required.index("terceiros") + 1, "terceiros_dados")
    return [f for f in required if data.get(f) in (None, "")]
