import java.util.List;
import java.util.Scanner;

/**
 * Punto de entrada por consola para la práctica de gestión de biblioteca (1º DAM).
 */
public class Main {
    /**
     * Ejecuta el menú interactivo de consola para gestionar libros y préstamos.
     *
     * @param args Argumentos de línea de comandos (no utilizados).
     */
    public static void main(String[] args) {
        Biblioteca biblioteca = new Biblioteca();
        Scanner sc = new Scanner(System.in);
        int opcion = -1;

        while (opcion != 0) {
            System.out.println("\n=== GESTIÓN DE BIBLIOTECA ===");
            System.out.println("1. Añadir libro");
            System.out.println("2. Listar libros");
            System.out.println("3. Buscar por título");
            System.out.println("4. Prestar libro");
            System.out.println("5. Devolver libro");
            System.out.println("0. Salir");
            System.out.print("Elige una opción: ");

            String entrada = sc.nextLine().trim();
            try {
                opcion = Integer.parseInt(entrada);
            } catch (NumberFormatException e) {
                System.out.println("Por favor, introduce un número válido.");
                continue;
            }

            switch (opcion) {
                case 1:
                    System.out.print("Título: ");
                    String titulo = sc.nextLine().trim();
                    System.out.print("Autor: ");
                    String autor = sc.nextLine().trim();
                    System.out.print("ISBN: ");
                    String isbn = sc.nextLine().trim();
                    if (biblioteca.agregarLibro(new Libro(titulo, autor, isbn))) {
                        System.out.println("Libro añadido.");
                    }
                    break;
                case 2:
                    biblioteca.listarLibros();
                    break;
                case 3:
                    System.out.print("Texto a buscar: ");
                    String texto = sc.nextLine().trim();
                    List<Libro> resultados = biblioteca.buscarPorTitulo(texto);
                    if (resultados.isEmpty()) {
                        System.out.println("No se encontraron coincidencias.");
                    } else {
                        for (Libro l : resultados) {
                            System.out.println(l);
                        }
                    }
                    break;
                case 4:
                    System.out.print("ISBN a prestar: ");
                    biblioteca.prestarLibro(sc.nextLine().trim());
                    break;
                case 5:
                    System.out.print("ISBN a devolver: ");
                    biblioteca.devolverLibro(sc.nextLine().trim());
                    break;
                case 0:
                    System.out.println("Saliendo...");
                    break;
                default:
                    System.out.println("Opción no reconocida.");
            }
        }
        sc.close();
    }
}
