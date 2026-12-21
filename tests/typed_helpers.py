"""Aserciones tipadas para las respuestas opcionales y los dobles de prueba."""


def require_value[T](value: T | None) -> T:
    """Exige que una respuesta opcional exista antes de consultar su contenido."""
    assert value is not None
    return value
