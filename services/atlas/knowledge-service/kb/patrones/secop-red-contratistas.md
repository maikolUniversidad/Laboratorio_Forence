---
title: Red de contratistas rotativa
namespace: patrones
tags: [secop, grafo, red, patron-tesis, multicaso]
pattern_id: SECOP-P03
pattern_version: 1.0
severity_base: CRITICAL
---

# Red de contratistas rotativa

## Qué detecta

Un conjunto de personas y sociedades que rota posiciones —hoy proponente,
mañana subcontratista, pasado interventor— alrededor de las mismas entidades.
Es el patrón que más se apoya en el grafo: la señal no está en ningún contrato
aislado sino en la topología.

## Construcción del grafo

Nodos: `Persona`, `Empresa`, `Entidad`, `Contrato`.
Aristas:

| Relación | Origen del dato |
|---|---|
| `REPRESENTA` | RUES / certificado de existencia |
| `PROPONE` | SECOP II, oferta presentada |
| `ADJUDICA` | SECOP II, acto de adjudicación |
| `SUBCONTRATA` | anexos del contrato |
| `INTERVENTOR_DE` | contrato de interventoría |
| `COMPARTE_DOMICILIO` | dirección de notificación normalizada |
| `SE_COMUNICA_CON` | evidencia forense — ver [[forense-coubicacion-temporal]] |

## Señales topológicas

- **Componente denso**: subgrafo con densidad > 0,4 y ≥ 5 nodos, donde la
  densidad esperada del acervo es < 0,05.
- **Rol invertido**: A es interventor de un contrato de B, y B es interventor
  de otro contrato de A. Es la señal más fuerte del patrón.
- **Nodo puente**: una persona con alta intermediación (*betweenness*) que
  conecta dos componentes que de otro modo no se tocan. Suele ser el
  articulador, no el beneficiario visible.
- **Ciclo corto**: ciclos de longitud 3 o 4 entre empresas vía representantes
  legales o suplentes.

## Umbrales de disparo

| Señal | MEDIUM | HIGH | CRITICAL |
|---|---|---|---|
| Densidad del componente | > 0,25 | > 0,40 | > 0,60 |
| Roles invertidos detectados | — | 1 | ≥ 2 |
| Entidades distintas alcanzadas por la red | 2 | 3 | ≥ 4 |
| Casos del acervo que tocan la red | 1 | 2 | ≥ 3 |

## Correlación multicaso

Cuando la red toca más de un caso, la alerta se emite con
`alert_type=ENTITY_COINCIDENCE` y arrastra `cross_case_evidence` con la cita de
cada caso implicado. Esto **no** autoriza a mezclar la evidencia de los casos:
solo se comparte la coincidencia de entidad, con su hash de origen.

## Contra-hipótesis obligatorias

1. Sector pequeño: en municipios con pocos proveedores, la densidad alta es
   estructural. Comparar contra la densidad base del mismo municipio.
2. Homonimia: dos personas distintas con el mismo nombre. Exigir documento de
   identidad o NIT antes de fusionar nodos.
3. Gremios y agremiaciones legítimas que comparten domicilio por estatuto.

Ver [[validacion-perito]] y [[lexico-colombiano-corrupcion]] para interpretar
las comunicaciones asociadas.
