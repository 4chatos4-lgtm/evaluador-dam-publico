import java.util.ArrayList;
import java.util.List;

/**
 * Gestiona el catálogo de libros y las operaciones de préstamo y devolución.
 */
public class Biblioteca {
    private final List<Libro> libros;

    /**
     * Crea una biblioteca inicialmente vacía.
     */
    public Biblioteca() {
        this.libros = new ArrayList<>();
    }

    /**
     * Registra un nuevo libro si no existe otro con el mismo ISBN.
     *
     * @param nuevo Libro que se desea incorporar al catálogo.
     * @return {@code true} si se añadió correctamente; {@code false} si el ISBN ya existe.
     */
    public boolean agregarLibro(Libro nuevo) {
        for (Libro libro : libros) {
            if (libro.getIsbn().equalsIgnoreCase(nuevo.getIsbn())) {
                System.out.println("Ya existe un libro con el ISBN: " + nuevo.getIsbn());
                return false;
            }
        }
        libros.add(nuevo);
        return true;
    }

    /**
     * Imprime por consola todos los libros registrados en la biblioteca.
     */
    public void listarLibros() {
        if (libros.isEmpty()) {
            System.out.println("La biblioteca no tiene libros registrados.");
            return;
        }
        for (Libro libro : libros) {
            System.out.println(libro);
        }
    }

    /**
     * Busca libros cuyo título contenga el texto indicado (sin distinguir mayúsculas).
     *
     * @param texto Subcadena a buscar en el título.
     * @return Lista de libros coincidentes.
     */
    public List<Libro> buscarPorTitulo(String texto) {
        List<Libro> encontrados = new ArrayList<>();
        String filtro = texto.toLowerCase();
        for (Libro libro : libros) {
            if (libro.getTitulo().toLowerCase().contains(filtro)) {
                encontrados.add(libro);
            }
        }
        return encontrados;
    }

    /**
     * Marca como prestado el libro identificado por su ISBN si está disponible.
     *
     * @param isbn Código ISBN del libro a prestar.
     * @return {@code true} si el préstamo se realizó; {@code false} en caso contrario.
     */
    public boolean prestarLibro(String isbn) {
        for (Libro libro : libros) {
            if (libro.getIsbn().equalsIgnoreCase(isbn)) {
                if (libro.isPrestado()) {
                    System.out.println("El libro ya está prestado.");
                    return false;
                }
                libro.setPrestado(true);
                System.out.println("Préstamo realizado correctamente.");
                return true;
            }
        }
        System.out.println("No se encontró ningún libro con ISBN " + isbn);
        return false;
    }

    /**
     * Registra la devolución de un libro previamente prestado.
     *
     * @param isbn Código ISBN del libro a devolver.
     * @return {@code true} si se marcó como disponible; {@code false} si no existe o no estaba prestado.
     */
    public boolean devolverLibro(String isbn) {
        for (Libro libro : libros) {
            if (libro.getIsbn().equalsIgnoreCase(isbn)) {
                if (!libro.isPrestado()) {
                    System.out.println("El libro no estaba prestado.");
                    return false;
                }
                libro.setPrestado(false);
                System.out.println("Libro devuelto correctamente.");
                return true;
            }
        }
        System.out.println("No se encontró ningún libro con ISBN " + isbn);
        return false;
    }
}
