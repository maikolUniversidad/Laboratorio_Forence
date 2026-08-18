"""
`ExpedienteId` — el tipo que hace difícil equivocarse.

Es una clase y no un alias de `str` a propósito. Con `str` nada impide esto:

    await repo.buscar_alertas(request.case_id)      # llega del cuerpo HTTP, sin validar
    await repo.buscar_alertas(usuario.expediente)   # ¿de qué expediente es este usuario?
    await repo.buscar_alertas("")                   # cadena vacía: filtro que no filtra

Los tres compilan, los tres parecen correctos leyéndolos por encima, y el tercero devuelve
documentos de todos los expedientes. En este sistema eso no es un bug de listado: es
prueba inadmisible.

Con un tipo propio, convertir una cadena en `ExpedienteId` es un acto explícito y visible
en el código —`ExpedienteId.desde_peticion(...)`— y ese punto es donde se comprueba que el
perito tiene acceso a ese expediente. La conversión deja de ser implícita, que es lo que
la hacía olvidable.
"""
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True, slots=True)
class ExpedienteId:
    """Identificador de expediente. Inmutable y validado en construcción."""

    valor: UUID

    def __post_init__(self) -> None:
        if not isinstance(self.valor, UUID):
            raise TypeError(
                f"ExpedienteId exige un UUID, no {type(self.valor).__name__}. "
                f"Usa ExpedienteId.desde_texto() si vienes de una cadena, para que la "
                f"conversion sea visible en el codigo."
            )

    @classmethod
    def desde_texto(cls, texto: str) -> ExpedienteId:
        """
        Construye desde cadena. Lanza si no es un UUID válido.

        Se llama así y no `parse` para que en la revisión de un pull request salte a la
        vista dónde una cadena externa se convierte en llave de aislamiento.
        """
        if not isinstance(texto, str) or not texto.strip():
            raise ValueError("El expediente no puede venir vacio")
        try:
            return cls(UUID(texto.strip()))
        except ValueError as err:
            raise ValueError(f"'{texto}' no es un identificador de expediente valido") from err

    def __str__(self) -> str:
        return str(self.valor)

    def __repr__(self) -> str:
        return f"ExpedienteId({self.valor})"
