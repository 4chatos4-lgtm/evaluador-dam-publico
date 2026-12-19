import java.util.ArrayList;
import java.util.Scanner;

// Todo en un mismo fichero, atributos públicos y sin control de duplicados ni devoluciones
public class Main {
    static class Libro {
        public String titulo;
        public String autor;
        public String isbn;
        public boolean prestado;

        public Libro(String t, String a, String i) {
            titulo = t;
            autor = a;
            isbn = i;
            prestado = false;
        }
    }

    public static void main(String[] args) {
        ArrayList<Libro> lista = new ArrayList<>();
        Scanner sc = new Scanner(System.in);
        int op = 0;

        while (op != 4) {
            System.out.println("1. Nuevo libro");
            System.out.println("2. Ver libros");
            System.out.println("3. Prestar");
            System.out.println("4. Salir");
            op = sc.nextInt();
            sc.nextLine();

            if (op == 1) {
                System.out.print("Titulo: ");
                String t = sc.nextLine();
                System.out.print("Autor: ");
                String a = sc.nextLine();
                System.out.print("ISBN: ");
                String i = sc.nextLine();
                lista.add(new Libro(t, a, i));
            } else if (op == 2) {
                for (int i = 0; i < lista.size(); i++) {
                    System.out.println(lista.get(i).titulo + " - " + lista.get(i).autor);
                }
            } else if (op == 3) {
                System.out.print("ISBN: ");
                String isbn = sc.nextLine();
                for (Libro l : lista) {
                    if (l.isbn == isbn) { // Error clásico de 1º DAM: comparar Strings con ==
                        l.prestado = true;
                        System.out.println("Prestado");
                    }
                }
            }
        }
    }
}
