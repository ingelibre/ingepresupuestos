# Conexión con IA (MCP)

IngePresupuestos puede atender a un asistente de IA (Claude, Codex, Gemini,
Cursor, VS Code…) mediante el protocolo MCP. El asistente consulta y edita los
presupuestos **con la aplicación abierta**; lo que hace se ve en la ventana.

## Encenderla

Está apagada por defecto.

1. Inicia sesión en IngePresupuestos.
2. **Configuración → Conexión con IA (MCP)**, o **IA → Conexión con IA
   (MCP)…** dentro de un proyecto. Marca **Conexión encendida**.
3. Elige tu cliente en **Conectar con**, pulsa **Copiar** y pega donde se indica.
   La línea ya es la de tu instalación:

| Instalación | Comando |
|---|---|
| Flatpak | `flatpak run com.ingepresupuestos.IngePresupuestos --mcp` |
| Snap | `snap run ingepresupuestos --mcp` |
| AppImage | `/ruta/IngePresupuestos.AppImage --mcp` |
| Windows | `…\ingepresupuestos-mcp.exe` (junto al programa) |
| Código fuente | `python3 scripts/ingepresupuestos_mcp.py` |

Ejemplo: `claude mcp add ingepresupuestos -- snap run ingepresupuestos --mcp`

La opción se recuerda: al volver a abrir la app e iniciar sesión, se enciende.
Al cerrar sesión se apaga.

## Herramientas

| Leer | |
|---|---|
| `list_projects`, `project_info`, `list_items` | Proyectos, sus datos, el árbol de partidas |
| `get_acu`, `get_metrados`, `totals` | Análisis, planilla, pie del presupuesto |
| `search_library`, `search_resources` | Biblioteca de partidas, catálogo de insumos |
| `validate` | Partidas sin metrado, sin ACU, con precio cero, etc. |
| `screenshot` | La vista del proyecto (nunca Configuración, usuarios ni acceso) |
| `get_specs`, `get_memoria` | Especificaciones técnicas (cuáles faltan y su texto) y memoria descriptiva. `get_specs` con `title_item_id` (las partidas de un título) o `item_ids` trae además, de cada partida, unidad, metrado, rendimiento y los insumos de su ACU por tipo, con los de sus sub-partidas: lo necesario para redactar un título en una sola llamada (40 por página con ACU; `next_offset` dice si hay más). `get_memoria` trae además el contexto para redactarla: datos generales, ubicación, plazo, sub-presupuestos, títulos de nivel 1 y 2 con sus montos, el pie impreso con el total en letras y las 25 partidas de mayor monto (`with_context: false` lo quita) |
| `get_overhead`, `get_formula` | Detalle de gastos generales; fórmula polinómica, K e incidencia de cada índice |
| `get_schedule`, `s_curve` | Cronograma con ruta crítica; curva S programada y real. `get_schedule` trae de cada partida su título, metrado, rendimiento y la duración calculada ⌈metrado / rendimiento⌉, y el plazo |
| `list_valuations`, `get_valuation` | Valorizaciones de obra y su detalle |
| `list_requirements`, `get_requirement` | Requerimientos de obra (Control de Obra): estado, categoría y tipo; el detalle con P.U., presupuestado, ya pedido y saldo, el total en letras, el TDR y el acero en varillas por diámetro |
| `bim_models`, `bim_diff` | Modelos registrados; qué cambió en el modelo |
| `where_used` | ¿Dónde se usa? un insumo, un CU de la biblioteca o una unidad (solo en los proyectos que ves) |
| `list_subitems` | Sub-partidas del proyecto, su PU y qué partidas las usan |
| `get_crews` | Categorías de mano de obra con su FSR y cuadrillas, con su `resource_id` |

| Escribir | |
|---|---|
| `edit_items`, `move_item`, `copy_item`, `delete_items`, `edit_acu` | Corregir lo que ya existe; mover y borrar renumeran |
| `update_project`, `set_footer` (y `get_footer` para leer) | Datos generales y pie |
| `create_project`, `add_items` | Proyecto nuevo; títulos y partidas (desde biblioteca, con su ACU) |
| `set_metrado` | Planilla o cantidad. Si ya hay planilla exige `replace: true` |
| `set_acu`, `set_price`, `set_schedule` | Análisis, precio del insumo **en ese proyecto**, cronograma. `set_schedule` toma las predecesoras por `item_id` (no por número de fila), rechaza un ciclo nuevo y avisa (`warnings`) si el fin pasa del plazo, si quedan partidas sin duración o si ya había ciclos |
| `set_specs`, `set_memoria` | Redactar especificaciones y memoria. No pisan un texto sin `replace: true` ni pierden imágenes sin `discard_images: true`. `set_specs` guarda igual pero responde `warnings` por partida si no tiene ACU o si MATERIALES o EQUIPOS nombran insumos que su ACU no tiene (sin tildes ni mayúsculas, tolera plurales; no avisa por lo genérico, como «herramientas manuales», ni en partidas globales o de servicio). `set_memoria` avisa si una línea de «presupuesto total» o «monto total» cita un monto que no es del presupuesto |
| `set_overhead` | Detalle de gastos generales u otro rubro del pie |
| `set_formula` | Fórmula polinómica, automática o con los grupos que se le den; los coeficientes los calcula la app. `preview: true` no guarda |
| `create_valuation`, `set_valuation_progress` | Valorizaciones: solo «En ejecución», nunca una cerrada ni lo que sale del cuaderno de obra |
| `create_requirement`, `set_requirement_tdr` | Requerimiento siguiente de una categoría, con insumos de los ACU del proyecto (no mano de obra: va por planilla), extras a mano o lo pendiente de la categoría (`from_balance`, como «precargar» en la app); y su TDR o especificaciones. Solo «En ejecución» y en un requerimiento abierto. Cerrar, reabrir y borrar se hacen en la app |
| `bim_apply`, `link_elements`, `show_in_model` | Registrar o actualizar el modelo, vincular, señalar en IngeTrazo |
| `export_report` | PDF, o Excel y Word de los reportes que los tienen, en una ruta absoluta; no sobrescribe sin `overwrite: true`. `sub_budget_id` saca un solo sub-presupuesto; `presupuesto_formula` separa por fórmula polinómica |
| `replace_resource` | Cambia un insumo por otro en los ACU de **un** proyecto (o de algunas partidas); no toca el catálogo |
| `multiply_quantities`, `set_separator` | Metrado × factor (con planilla, agrega la fila «Factor ×f»); línea simple, gruesa o doble bajo una fila |
| `create_subitem`, `purge_subitems` | Sub-partida vacía, desde la biblioteca o desde una partida; borrar las que nadie usa. `set_acu` las mete en un ACU con `subitem_id` |
| `undo_last` | Deshace el último cambio hecho por el asistente |

Las partidas con elementos BIM vinculados se miden por el modelo: `set_metrado`
se niega en ellas y `multiply_quantities` las salta. El catálogo y la biblioteca
son de solo lectura: «Reemplazar por…» en todo el catálogo, unir unidades y
«Empezar con base limpia» se hacen en la app, porque cambian datos que
`undo_last` no puede devolver. Las cuadrillas y el FSR también se editan en la
app (crean y re-precian insumos del catálogo).

Los cronogramas que exporta `export_report` son los del reporte general, no el
Gantt con las opciones de la pestaña Cronograma.

## Simular

Casi todas las escrituras aceptan `dry_run: true`: no se guarda nada y responden
qué pasaría y el total antes y después. No lo admiten `create_project`,
`undo_last`, `create_valuation`, `bim_apply` ni `link_elements` (para el modelo
está `bim_diff`); `set_formula` usa `preview`.

## Pedidos listos

El cliente los ofrece en su menú: presupuestar el modelo BIM, revisar el
presupuesto, qué cambió en el modelo, presupuesto desde una descripción, redactar
especificaciones, redactar la memoria descriptiva, armar el cronograma de obra,
armar un requerimiento con su TDR y armar la fórmula polinómica.

Los que redactan documentos usan el mismo texto base que la IA de la app
(`core/prompts_ia.py`): las especificaciones salen con las mismas siete
secciones (descripción, materiales, equipos y herramientas, método de
ejecución, control de calidad, método de medición y forma de pago) y la
memoria con las mismas diez; el cronograma sigue la misma secuencia
constructiva que «Auto-programar con IA», y el TDR las mismas instrucciones
que «Generar con IA» de Control de Obra.

## Deshacer

Cada cambio es una sola transacción: si algo falla, no queda nada a medias.
Antes de cambiar, la app guarda el estado del proyecto (hasta 20 cambios, en la
carpeta de datos, `deshacer_ia/`). **Deshacer lo último de la IA** (menú IA
o la ventana de conexión) lo devuelve con los mismos identificadores.

Si editaste el proyecto después, avisa: deshacer también perdería lo tuyo. Solo
continúa si lo confirmas tú en la app; el asistente no puede forzarlo.

Mientras escribes en una celda, tienes un diálogo abierto o especificaciones,
memoria o fórmula sin guardar, los cambios del asistente se rechazan con «ocupado». Las lecturas
sí se atienden.

## Seguridad

- Escucha solo en `127.0.0.1`, en un puerto libre distinto cada vez.
- Cada vez que se enciende crea un token al azar y lo deja en un archivo que solo
  tu usuario puede leer (`0600`). Sin el token no se atiende nada. Lo que no sea
  el protocolo (por ejemplo HTTP desde una página web) corta la conexión.
- No ejecuta código ni SQL. No lee la tabla de usuarios ni la configuración, donde
  están las claves de IA.
- Respeta la sesión: proyectos ajenos no se ven, los invitados solo leen, y un
  proyecto en un estado bloqueado no se edita.
- **Privacidad:** lo que el asistente lee viaja al proveedor de IA que uses.

El token protege de otros usuarios y de páginas web, no de un programa malicioso
que ya corra con tu propia cuenta: ese puede leer tus archivos igualmente.

## Con IngeTrazo, sin IA

**BIM → Traer de IngeTrazo abierto…** lee los metrados del modelo abierto en
IngeTrazo (con su puente de IA encendido) y abre la ventana BIM. No interviene
ninguna IA. Necesita un IngeTrazo con la herramienta `get_takeoff`.

## Si no conecta

- «No hay ningún IngePresupuestos…»: abre la app, inicia sesión y enciende la
  conexión.
- Flatpak de Flathub: ese paquete no comparte carpetas personales, así que el
  registro no es visible entre procesos. Se arregla con
  `flatpak override --user --filesystem=~/.local/state/ingepresupuestos:create --filesystem=~/.local/state/ingetrazo:ro com.ingepresupuestos.IngePresupuestos`
  (sin verificar). El Flatpak de la web no lo necesita.
- Microsoft Store: la carpeta del paquete puede no ser ejecutable desde otros
  programas. Usa el instalador normal si el cliente no arranca el comando.

## Cómo está hecho

Cliente ⇄ stdio (JSON-RPC) ⇄ `core/mcp_stdio.py` (solo biblioteca estándar; sin
Qt ni SQLite) ⇄ TCP local, una línea JSON por petición ⇄ `views/mcp_puente.py`
(hilo principal de Qt) ⇄ `core/mcp_operaciones.py`.

`core/mcp_esquemas.py` es la fuente única de los esquemas; `core/mcp_registro.py`
publica y descubre instancias; `core/mcp_deshacer.py` guarda y restaura;
`core/ingetrazo_puente.py` habla con IngeTrazo. Pruebas:
`tests/test_mcp_sesion.py` (app y servidor reales), `tests/test_mcp_operaciones.py`
y `tests/test_ingetrazo_puente.py`.
