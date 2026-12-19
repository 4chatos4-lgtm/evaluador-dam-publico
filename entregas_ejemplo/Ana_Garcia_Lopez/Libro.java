/**
 * Modelo de datos de un libro perteneciente al catálogo de la biblioteca.
 */
public class Libro {
    private String titulo;
    private String autor;
    private String isbn;
    private boolean prestado;

    /**
     * Construye un nuevo libro inicialmente disponible.
     *
     * @param titulo Título de la obra.
     * @param autor Autor o autora del libro.
     * @param isbn Código ISBN identificador.
     */
    public Libro(String titulo, String autor, String isbn) {
        this.titulo = titulo;
        this.autor = autor;
        this.isbn = isbn;
        this.prestado = false;
    }

    /**
     * Obtiene el título del libro.
     *
     * @return Título actual.
     */
    public String getTitulo() {
        return titulo;
    }

    /**
     * Actualiza el título del libro.
     *
     * @param titulo Nuevo título.
     */
    public void setTitulo(String titulo) {
        this.titulo = titulo;
    }

    /**
     * Obtiene el autor del libro.
     *
     * @return Nombre del autor.
     */
    public String getAutor() {
        return autor;
    }

    /**
     * Actualiza el autor del libro.
     *
     * @param autor Nuevo nombre del autor.
     */
    public void setAutor(String autor) {
        this.autor = autor;
    }

    /**
     * Obtiene el código ISBN inmutable del libro.
     *
     * @return Código ISBN.
     */
    public String getIsbn() {
        return isbn;
    }

    /**
     * Indica si el libro se encuentra actualmente prestado.
     *
     * @return {@code true} si está prestado; {@code false} si está disponible.
     */
    public boolean isPrestado() {
        return prestado;
    }

    /**
     * Cambia el estado de préstamo del libro.
     *
     * @param prestado Nuevo estado de préstamo.
     */
    public void setPrestado(boolean prestado) {
        this.prestado = prestado;
    }

    /**
     * Devuelve una representación legible del libro con su estado actual.
     *
     * @return Cadena formateada con ISBN, título, autor y disponibilidad.
     */
    @Override
    public String toString() {
        String estado = prestado ? "Prestado" : "Disponible";
        return String.format("[%s] \"%s\" - %s (%s)", isbn, titulo, autor, estado);
    }
}
