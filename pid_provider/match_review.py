"""
Revisão da nota do candidato que query_params.compare() reprovou.

O mesmo artigo pode ter dados diferentes em cada coleção, principalmente se o
XML foi convertido do HTML do site clássico. Ex., em Psicologia USP (scl e psi):

- v19n1-a06: o corpo começa pela página de rosto em scl e pelo texto em psi;
- v18n2-a01: tem título e nenhum autor em scl, e autor e nenhum título em psi.

A nota é recalculada sem os dados que não servem para comparar, somente se os
dois documentos estão na mesma posição do mesmo fascículo (ver is_same_position_in_issue).
"""

BODY_LABEL = "body_fragment"
BODY_FINGERPRINT_LABEL = "body_fragment_fingerprint"

# nota do dado igual nos dois documentos
EXACT_MATCH_SCORE = 1.0
# semelhança mínima dos títulos (ex.: 0.99, se difere na pontuação)
MIN_TITLES_RATE = 0.9
# semelhança mínima dos trechos iniciais do corpo para considerar que são do
# mesmo texto (ex.: 0.97, se um deles começa com o nome da seção, "Editorial")
MIN_BODY_RATE = 0.9
# trecho menor que este (em caracteres) não basta para identificar o texto
MIN_BODY_LENGTH = 120

ISSUE_FIELDS = ("pub_year", "volume", "number", "suppl")
PAGE_FIELDS = ("elocation_id", "fpage")
# os 5 últimos dígitos do pid v2 são a ordem do artigo no fascículo
PID_V2_LENGTH = 23
ORDER_LENGTH = 5


def get_order(pid_v2):
    if pid_v2 and len(pid_v2) == PID_V2_LENGTH:
        return pid_v2[-ORDER_LENGTH:]


def is_same_issue(registered, input_position):
    """
    Indica se os documentos são do mesmo ano, volume, número e suplemento.
    Sem volume e sem número (ex.: ahead of print), não há fascículo.
    """
    if not (input_position["volume"] or input_position["number"]):
        return False
    return all(
        (getattr(registered, field) or None) == (input_position[field] or None)
        for field in ISSUE_FIELDS
    )


def is_same_position_in_issue(registered, input_data):
    """
    Indica se os documentos são do mesmo fascículo e, nele, têm a mesma página
    inicial, o mesmo elocation-id ou a mesma ordem (final do pid v2)
    """
    input_position = input_data.get("position")
    if not input_position or not is_same_issue(registered, input_position):
        return False
    if any(
        input_position[field] and getattr(registered, field) == input_position[field]
        for field in PAGE_FIELDS
    ):
        return True
    order = get_order(input_data.get("pid_v2"))
    return bool(order) and order in map(get_order, registered.pid_v2_list)


def has_value(value):
    """
    Indica se há dado para comparar (ex.: [""] é título ausente)
    """
    return any(value) if isinstance(value, list) else bool(value)


def is_mismatch_due_to_missing_data(item):
    """
    Indica se o dado foi considerado diferente porque falta em um dos documentos
    """
    return (
        not item.get("ignored")
        and item["score"] != EXACT_MATCH_SCORE
        and not (has_value(item["registered"]) and has_value(item["input_data"]))
    )


def get_scores(response):
    return {item["label"]: item["score"] for item in response["items"]}


def has_same_titles_and_authors(response, registered_data):
    """
    Indica se os documentos têm os mesmos autores e praticamente os mesmos
    títulos. Dado ausente nos dois não conta como igual.
    """
    if not (
        has_value(registered_data.get("article_titles"))
        and registered_data.get("z_surnames")
    ):
        return False
    scores = get_scores(response)
    return (
        scores["article_titles"] >= MIN_TITLES_RATE
        and scores["z_surnames"] == EXACT_MATCH_SCORE
    )


def has_similar_body_beginning(response, registered_data, input_data):
    """
    Indica se os corpos dos dois documentos começam praticamente iguais
    """
    fragments = (registered_data.get(BODY_LABEL), input_data.get(BODY_LABEL))
    if any(len(fragment or "") < MIN_BODY_LENGTH for fragment in fragments):
        return False
    return get_scores(response)[BODY_LABEL] >= MIN_BODY_RATE


def get_labels_to_ignore(response, registered_data, input_data):
    """
    Dados que não servem para comparar os dois documentos:

    - o corpo, se os títulos e os autores são os mesmos;
    - o que falta em um dos documentos, se os corpos começam praticamente
      iguais. O fingerprint do corpo também, pois muda com qualquer diferença.
    """
    if has_same_titles_and_authors(response, registered_data):
        return {BODY_LABEL, BODY_FINGERPRINT_LABEL}
    if has_similar_body_beginning(response, registered_data, input_data):
        missing = {
            item["label"]
            for item in response["items"]
            if is_mismatch_due_to_missing_data(item)
        }
        return missing and missing | {BODY_FINGERPRINT_LABEL}
    return set()


def recalculate_score_excluding_fields(response, labels):
    """
    Resultado de compare() recalculado sem os itens indicados
    """
    items = [
        (
            {**item, "score": EXACT_MATCH_SCORE, "ignored": True}
            if item["label"] in labels
            else item
        )
        for item in response["items"]
    ]
    scores = [item["score"] for item in items if not item.get("ignored")]
    total_score = float(sum(scores))
    return {
        "items": items,
        "total_score": total_score,
        "percentual_score": total_score / len(scores) if scores else 0.0,
    }


def review_match(response, registered, registered_data, input_data):
    """
    Revê o resultado de compare() que reprovou o registro. Os demais dados
    presentes nos dois documentos continuam valendo.

    Retorna o mesmo resultado, se não há o que desconsiderar ou se os
    documentos não estão na mesma posição do mesmo fascículo.
    """
    labels = get_labels_to_ignore(response, registered_data, input_data)
    if not labels or not is_same_position_in_issue(registered, input_data):
        return response
    return recalculate_score_excluding_fields(response, labels)


def review_responses(responses, items, input_data, min_rate):
    """
    Revê os resultados de compare(), por id do registro, se nenhum foi aprovado

    Se há aprovado, não revê: o reprovado não deve concorrer com quem foi
    aprovado por todos os dados (ex.: registros já duplicados do mesmo artigo).
    """
    if any(item["percentual_score"] > min_rate for item in responses.values()):
        return responses
    return {
        item_id: review_match(
            response, items[item_id], items[item_id].data_to_compare, input_data
        )
        for item_id, response in responses.items()
    }
