# Práctica 4 · Programación (1º DAM): Gestión de Biblioteca

Desarrolla una aplicación de consola en **Java** para gestionar los libros de una pequeña biblioteca aplicando Programación Orientada a Objetos.

## Requisitos obligatorios

1. **Clase `Libro`**:
   - Atributos privados: `titulo` (`String`), `autor` (`String`), `isbn` (`String`) y `prestado` (`boolean`, por defecto `false`).
   - Constructor que inicialice título, autor e ISBN.
   - Métodos `get` y `set` necesarios, y método `toString()` que muestre la información del libro indicando si está disponible o prestado.

2. **Clase `Biblioteca`**:
   - Debe almacenar los libros en un `ArrayList<Libro>`.
   - Métodos requeridos:
     - `agregarLibro(Libro libro)`: añade un libro evitando duplicados por ISBN.
     - `listarLibros()`: muestra todos los libros registrados (o un aviso si la lista está vacía).
     - `buscarPorTitulo(String texto)`: busca libros cuyo título contenga el texto (sin distinguir mayúsculas/minúsculas).
     - `prestarLibro(String isbn)`: marca el libro como prestado si existe y está disponible; si no existe o ya está prestado, muestra un mensaje informativo.
     - `devolverLibro(String isbn)`: marca el libro como disponible si estaba prestado.

3. **Clase principal `Main`**:
   - Menú interactivo por consola con `Scanner` que permita ejecutar todas las operaciones anteriores y salir del programa.
   - Controlar que opciones inválidas no provoquen la caída del programa.
