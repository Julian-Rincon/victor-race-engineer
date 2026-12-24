# Radio: antes y después

Misma carrera simulada de 10 vueltas en Spa, mismos eventos y preguntas. Antes: `aac8ea8`. Segundos: Piper en CPU. Sin spotter (no cambió).
Las respuestas del LLM de la versión anterior son reales: tres salen del log de la carrera y el resto están en `llm.json` (el nombre del piloto se sustituyó antes de enviar nada). En 3 llamadas la nube no respondió y la versión anterior usa su texto de respaldo, más corto: eso favorece al «antes».

## Medidas

| Medida | Antes | Después |
|---|---:|---:|
| Mensajes | 62 | 17 |
| Mensajes por vuelta | 6.2 | 1.7 |
| Palabras en total | 947 | 90 |
| Palabras por mensaje | 15.3 | 5.3 |
| Mensaje más largo (palabras) | 59 | 7 |
| Segundos hablando | 416.1 | 34.6 |
| Segundos por vuelta | 41.6 | 3.5 |

## Transcripción lado a lado

| Vuelta | Antes | Después |
|---|---|---|
| Salida | Briefing de pre-carrera. Ajusta el alerón trasero a posición media‑alta (≈70 % del rango) y pon 28 psi delante y 29 psi atrás para mantener el rango óptimo de 75‑95 °C. Con 26 L a 2,7 L/vuelta tienes suficiente combustible y los Hard son el compuesto correcto para la pista seca. | Ojo en Pouhon: ahí sueles perder tiempo. |
| 1 | ¡Coño! Daño de golpe — morro 26%, difusor 29%, izquierda 30%, derecha 11%. Puedes seguir con cuidado. Considera boxes si empeora.<br>Vuelta 1, 153.935 s, segundo puesto, a 0.5 s del líder. Mantén ritmo constante, frena progresivo y temprano, y protege los neumáticos para la siguiente vuelta. ¡Así se hace, Julián, récord personal y estamos a un paso del podio! | Golpe a la izquierda. Puedes seguir. |
| 2 | Vas 2.3 por detrás de tu mejor vuelta.<br>Vuelta 2, 156.243 s, liderando. Conserva el ritmo, frena progresivo y temprano y mantén la presión de los neumáticos para la próxima vuelta. | Ahorra un cinco por ciento y llegas.<br>Ahora primero. |
| 3 | Esa vuelta fue 2.3 segundos más lenta que la anterior. Recupera el ritmo.<br>Fuera de pista, vuelve con cuidado.<br>Vas 0.9 por detrás de tu mejor vuelta.<br>[Piloto] ¿cómo voy de combustible?<br>Tienes 18.8 L, suficiente para unas 7 vueltas más al consumo actual de 2.70 L/vuelta. Mantén el ritmo, ahorra un poco en aceleraciones y planifica el box en la ventana de 5‑6 vueltas para no quedarte sin combustible.<br>En Pouhon frena progresivo y temprano, mantén la línea interior y suelta el acelerador suavemente al salir para evitar sobreviraje y ganar los 0.35 s perdidos. | [Piloto] ¿cómo voy de combustible?<br>No alcanza. Ahorra un seis por ciento.<br>Torres se acerca, a nueve décimas. |
| 4 | Vas 0.3 más rápido que tu mejor vuelta.<br>Vuelta 4, 153.600 s, liderando. ¡Perfecto, Piloto, esa vuelta muestra todo tu potencial, sigue así y el podio es nuestro! | (silencio) |
| 5 | Temperatura trasera der en 100°C, fuera del rango óptimo. Cuida las curvas lentas.<br>Fuera de pista, vuelve con cuidado.<br>Temperatura trasera der en 100°C, fuera del rango óptimo. Cuida las curvas lentas.<br>Vas 0.5 por detrás de tu mejor vuelta.<br>[Piloto] ¿qué tal las gomas?<br>Los neumáticos están al límite (RL/RR 99‑100 °C) y aún con 97 % de vida, mantén presión y evita sobrecargas; frena progresivo y temprano para conservar temperatura y desgaste. Mantén el ritmo y planifica el box en la próxima ventana de 4‑5 vueltas antes de que la degradación baje del 70 %.<br>Temperatura trasera der en 100°C, fuera del rango óptimo. Cuida las curvas lentas.<br>Vuelta 5, 154.100 s, segundo puesto. En Pouhon frena progresivo y temprano, mantén la trazada interior y suelta el acelerador suavemente al salir para recobrar los 0.35 s perdidos. | [Piloto] ¿qué tal las gomas?<br>Traseras calientes. Delanteras bien. |
| 6 | Temperatura trasera der en 99°C, fuera del rango óptimo. Cuida las curvas lentas.<br>Temperatura trasera der en 99°C, fuera del rango óptimo. Cuida las curvas lentas.<br>Vas 1.3 por detrás de tu mejor vuelta.<br>[Piloto] ¿a cuánto está el de delante?<br>Estás a 0.9 s del líder, pero lo vas ganando 0.5 s por vuelta; Pérez está 1.9 s detrás, cerrando a 0.6 s por vuelta.<br>Temperatura trasera der en 99°C, fuera del rango óptimo. Cuida las curvas lentas.<br>Ventana de pit abierta — 3.9 vueltas de combustible. ¿Entras esta vuelta o la siguiente?<br>Vuelta 6, 154.900 s, segundo puesto. En Pouhon frena progresivo y temprano, mantén la trazada interior y suelta el acelerador suavemente al salir para recobrar los 0.35 s perdidos. | [Piloto] ¿a cuánto está el de delante?<br>Delante Torres, nueve décimas.<br>Perez se acerca, a uno coma nueve. |
| 7 | Esa vuelta fue 0.8 segundos más lenta que la anterior. Recupera el ritmo.<br>Combustible bajo — 3.5 vueltas. Prepara la estrategia de pit.<br>Ventana de pit abierta — 3.4 vueltas de combustible. ¿Entras esta vuelta o la siguiente?<br>Vas 1.6 por detrás de tu mejor vuelta.<br>Combustible bajo — 3.0 vueltas. Prepara la estrategia de pit.<br>Ventana de pit abierta — 3.0 vueltas de combustible. ¿Entras esta vuelta o la siguiente?<br>Vuelta 7, 155.200 s, segundo puesto. En Pouhon frena progresivo y temprano, mantén la línea interior y suelta el acelerador suavemente al salir para recuperar los 0.35 s perdidos. | Para llegar, ahorra un diez por ciento.<br>Perez se acerca, a uno coma tres. |
| 8 | Combustible bajo — 2.6 vueltas. Prepara la estrategia de pit.<br>Ventana de pit abierta — 2.6 vueltas de combustible. ¿Entras esta vuelta o la siguiente?<br>Ventana de pit abierta — 2.2 vueltas de combustible. ¿Entras esta vuelta o la siguiente?<br>Combustible bajo — 2.2 vueltas. Prepara la estrategia de pit.<br>¡Perdiste 2 puestos de golpe! Posible contacto de Perez. Mantén la cabeza fría, Julián.<br>Vas 2.0 por detrás de tu mejor vuelta.<br>¡Julián, combustible crítico — 1.8 vueltas! Box ahora o siguiente.<br>Combustible bajo — 1.7 vueltas. Prepara la estrategia de pit.<br>Vuelta 8, 2:35.600. 4° de 8 (1 detrás del podio). | Box, box. Combustible. |
| 9 | ¡Julián, combustible crítico — 1.6 vueltas! Box ahora o siguiente.<br>¡Julián, combustible crítico — 1.4 vueltas! Box ahora o siguiente.<br>Combustible bajo — 1.3 vueltas. Prepara la estrategia de pit.<br>¡Julián, combustible crítico — 1.2 vueltas! Box ahora o siguiente.<br>Vas 0.4 por detrás de tu mejor vuelta.<br>¡Julián, combustible crítico — 1.0 vueltas! Box ahora o siguiente.<br>[Piloto] ¿qué hago ahora?<br>Mantén ritmo constante y protege tus neumáticos: frena progresivo y temprano en cada curva, suelta el acelerador suavemente al salir y aprovecha la ventaja de 0,5 s por vuelta para cerrar la brecha con Torres antes de que el desgaste aumente. Considera un box en la próxima ventana de 4‑5 vueltas si la temperatura de los neumáticos sigue subiendo.<br>Combustible bajo — 0.9 vueltas. Prepara la estrategia de pit.<br>¡Julián, combustible crítico — 0.8 vueltas! Box ahora o siguiente.<br>Vuelta 9, 154.000 s, tercero. En Pouhon frena progresivo y temprano, mantén la trazada interior y suelta el acelerador suavemente al salir para recobrar los 0.35 s perdidos. | [Piloto] ¿qué hago ahora?<br>Box en esta vuelta.<br>Entra ahora. Casi sin combustible. |
| 10 | ¡Julián, combustible crítico — 0.6 vueltas! Box ahora o siguiente.<br>Combustible bajo — 0.5 vueltas. Prepara la estrategia de pit.<br>¡Julián, combustible crítico — 0.4 vueltas! Box ahora o siguiente.<br>¡Julián, combustible crítico — 0.2 vueltas! Box ahora o siguiente.<br>Vas 0.2 más rápido que tu mejor vuelta.<br>¡Julián, combustible crítico — 0.1 vueltas! Box ahora o siguiente.<br>Combustible bajo — 0.1 vueltas. Prepara la estrategia de pit.<br>¡Julián, combustible crítico — 0.1 vueltas! Box ahora o siguiente.<br>Vuelta 10, 2:33.400. Vuelta rápida. Tercero, en el podio.<br>Carrera terminada. Tercero, en el podio. Mejor vuelta 2:33.400, 10 vueltas. | A boxes ya. Combustible.<br>¡Récord, Julián! Treinta y tres cuatro.<br>Terminas tercero. Buena carrera. |

## Situaciones reales del log `carrera-spa-2026-11-06.log`

El «antes» es el texto literal del log. El «después» es lo que dice el código nuevo ante la misma situación (sin LLM).

| # | Antes (log) | Palabras | s | Después | Palabras | s |
|---|---|---:|---:|---|---:|---:|
| 1 | ¡Carrera en marcha! | 3 | 1.1 | (silencio) | 0 | 0.0 |
| 2 | Gomas frías — 57°C. Dale dos vueltas antes de atacar los límites. | 11 | 4.8 | Gomas frías, dos vueltas con calma. | 6 | 2.2 |
| 3 | ¡Coño! Daño de golpe — morro 26%, difusor 29%, izquierda 30%, derecha 11%. ¿Cómo responde el coche, Julián? | 17 | 8.5 | ¡Uf! Golpe a la izquierda. Puedes seguir. | 7 | 2.6 |
| 4 | Vuelta 1, 153.935 s, segundo puesto, a 0.5 s del líder. Mantén ritmo constante, frena progresivo y temprano, y protege los neumáticos para la siguiente vuelta. ¡Así se hace, Julián, récord personal y estamos a un paso del podio! | 39 | 16.3 | (silencio) | 0 | 0.0 |
| 5 | ¡Fuera de pista, Julián! Cuidado al reincorporarte. | 7 | 3.1 | (silencio) | 0 | 0.0 |
| 6 | Vuelta proyectada 155.146s, +1.21s vs tu mejor. Hay margen aquí. | 10 | 7.5 | (silencio) | 0 | 0.0 |
| 7 | Vuelta 2, 156.243 s, liderando. Conserva el ritmo, frena progresivo y temprano y mantén la presión de los neumáticos para la próxima vuelta. | 23 | 10.7 | Ahora primero. | 2 | 1.0 |
| 8 | Bajaste 2.3s esta vuelta respecto a la anterior. Rival cerrando — revisa el ritmo. | 13 | 5.3 | Torres se acerca, a ocho décimas. | 6 | 2.1 |
| 9 | En Pouhon, frena progresivo y temprano, mantén el ángulo del stick constante y acelera suavemente al salir para evitar perder tracción. | 21 | 8.0 | Treinta y cinco dos. | 4 | 1.4 |
| 10 | Vuelta proyectada 153.610s — vas camino de récord personal. | 8 | 5.0 | (silencio) | 0 | 0.0 |
| 11 | Briefing de pre-carrera. Ajusta el alerón trasero a posición media‑alta (≈70 % del rango) y pon 28 psi delante y 29 psi atrás para mantener el rango óptimo de 75‑95 °C. Con 26 L a 2,7 L/vuelta tienes suficiente combustible y los Hard son el compuesto correcto para la pista seca. | 50 | 22.5 | Ojo en Pouhon: ahí sueles perder tiempo. | 7 | 2.7 |
