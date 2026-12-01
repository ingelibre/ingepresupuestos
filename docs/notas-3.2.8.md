# IngePresupuestos 3.2.8

Versión de pedidos de usuarios: ACU que se editan juntos, ajustar el presupuesto a un monto, desperdicio por insumo y cargas sociales de Argentina.

- **Asignar un ACU de la biblioteca a una partida que ya existe.** Clic derecho ▸ «Asignar ACU de la biblioteca…» (o el botón «De la biblioteca…» del ACU): la partida conserva su nombre, unidad y metrado, y eliges si el ACU reemplaza al actual o se suma a él.
- **Partidas con ACU vinculado.** Selecciona varias partidas y elige «Vincular ACU…»: al editar el ACU de una, cambian todas. Un aviso en el ACU dice con cuántas está vinculada, «Desvincular ACU» la separa y «Duplicar con ACU vinculado» crea una copia que sigue al original.
- **Ajustar a un importe.** Escribe el total al que quieres llegar y el programa lo reparte: en todas las partidas, solo en las seleccionadas o solo en la utilidad. Antes de aplicar ves la vista previa con la diferencia que queda por redondeo, y Ctrl+Z lo deshace todo.
- **Desperdicio por insumo.** Nueva columna «Desp. %» en el ACU para materiales y subcontratos: el precio unitario, la lista de insumos y los reportes usan la cantidad con desperdicio, y el PDF del ACU lo indica. En los proyectos sin desperdicio no cambia ningún número.
- **Cargas sociales en % (Argentina).** En Cuadrillas (FSR), el método «Cargas sociales en %» trae la planilla de la UOCRA (235,64 %) y se puede editar fila por fila. Los proyectos de Argentina empiezan con él; el de México sigue igual.
- **Administrador de la obra y proveedor.** Un campo nuevo en los datos del proyecto, con filtro en Inicio, y otro en cada insumo, con columna, filtro y la sección «Insumos por proveedor» en el reporte de insumos. Si no los usas, pantallas y reportes quedan como antes.
- **Atajos para todos los perfiles.** Ctrl+B (buscar) y F6 a F11 (reportes) funcionan con cualquier perfil de teclas; los perfiles se llaman «Clásico A» y «Clásico B», y Configuración ▸ Atajos de teclado muestra las teclas del perfil que elijas.
- **Correcciones:**
  - El monto en letras («Son: …») no coincidía con el total si nunca se había abierto la pestaña «Pie».
  - Con montos muy grandes, algunos reportes fallaban al generarse, y en los cronogramas por período y la Valorización de Control de Obra las cifras salían pegadas o diminutas.
  - Un botón del presupuesto no mostraba su ícono, y los montos del gráfico de resumen ya no se parten en dos líneas.
  - Botones con símbolos que en algunos equipos no se veían (cerrar, alinear texto, deshacer) ahora usan íconos o símbolos que siempre se ven.
  - La × de un filtro en Inicio lo quita, en vez de abrir el menú.

Gracias a quienes escribieron con sus pedidos desde Perú, Argentina, Colombia y México.
