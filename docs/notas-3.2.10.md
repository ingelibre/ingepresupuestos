# IngePresupuestos 3.2.10

Versión de correcciones: más de 80 arreglos tras una revisión a fondo de la 3.2.8, el AppImage que vuelve a abrir en Debian, Ubuntu 24.04 y Mint, y la app que cabe en pantallas chicas.

- **El AppImage vuelve a abrir en Debian 12 y 13, Ubuntu 22.04 y 24.04 y Linux Mint.** Desde la 3.2.4 se cerraba al arrancar en esos sistemas. Si dejaste de actualizar por eso, esta versión abre con tus proyectos de siempre.
- **Cuentas en las celdas de metrados.** Escribe «2+3», «(3.20-0.25)*2» o «2x3» en la planilla de metrados y se guarda el resultado. Antes «2+3» se guardaba como 23.
- **Valorizaciones más seguras.** Dos valorizaciones ya no pueden compartir días, y una valorización cerrada conserva su monto aunque después cambie el precio unitario de una partida. Al reabrirla vuelve a tomar el precio vigente.
- **Valorizado por días laborables.** En el cronograma valorizado puedes repartir el monto de cada partida por días laborables en vez de días calendario.
- **Planilla de acero.** Desde la pestaña Acero de Metrados, «Imprimir…» y «Exportar Excel» sacan solo la planilla de acero, con el N° de estructuras y el parcial que cuadra.
- **Pantallas chicas.** La app cabe en 1366×768 con la escala al 125 %: la barra lateral se desplaza, la columna PARCIAL se ve entera, el inicio de sesión se ajusta a la pantalla, la barra de menú del proyecto guarda tras «»» lo que no cabe, y los títulos largos terminan en «…» en vez de cortarse.
- **Solo lectura.** En un proyecto en revisión, aprobado o en ejecución, el pie de presupuesto, el ACU, las especificaciones, la memoria y el cuaderno de obra ya no se pueden modificar por accidente, y sus botones se ven apagados.
- **Reportes más rápidos.** El Reporte Completo arma cada sección una sola vez, y los Excel grandes (presupuesto, ACU, cronogramas) se generan mucho más rápido.
- **Correcciones:**
  - Borrar un proyecto desde Inicio dejaba sus partidas, ACU y valorizaciones en la base. Ahora se borra todo, y al actualizar se limpian los restos de los proyectos borrados antes.
  - Lo escrito en especificaciones y memoria podía perderse al cambiar de partida, y «Ampliar sección» borraba imágenes y formato del resto.
  - Reportes y Excel agrupan las partidas por sub-presupuesto, y el Gantt y la Curva S en PDF siguen a la programación (CPM).
  - Un ciclo de predecesoras ya no dispara las fechas del cronograma.
  - Un proyecto nuevo o importado toma la moneda y el pie de presupuesto de su país.
  - Cambiar el tipo o la unidad de un insumo desde el ACU recalcula el precio unitario, y «Reemplazar por…» cambia todas sus líneas.
  - Un PDF que no se pudo escribir entero (por ejemplo, con el disco lleno) avisa del error en vez de quedar a medias.
  - Una base de datos dañada ya no se respalda encima de las copias buenas.
  - «Editar proyecto» abre y vuelve sin la pausa de antes, y el Centro de Reportes se arma más rápido.

Gracias a quienes escribieron desde Perú, Argentina, Venezuela y Brasil con sus reportes.
