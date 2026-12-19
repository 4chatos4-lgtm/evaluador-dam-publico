# Práctica: Usuarios, Grupos y Permisos en Linux (Mortadelo y Filemón)

## Parte 1 · Usuarios y grupos (pasos 1-15)
1. Crear `mortadelo` (`adduser`).
2. Crear `filemon` (`useradd -m -b "/home/filemor" -d "/home/filemon" -u 1002 -s /bin/bash -U filemon`) y contraseña (`passwd`). *(Nota: `-b` es redundante con `-d`.)*
3. Crear grupo `agentes`.
4. Añadir `mortadelo` y `filemon` a `agentes`.
5. Hacer a `filemon` administrador de `agentes` (`gpasswd -A filemon agentes`).
6. Entrar como `mortadelo` (`su - mortadelo`).
7. Crear fichero y comprobar dueño/grupo (`ls -l`: `mortadelo:mortadelo`).
8. Cambiar grupo del fichero a `agentes` (`chgrp`).
9. Cambiar grupo primario de `mortadelo` a `agentes` (`usermod -g agentes mortadelo` permanente, o `newgrp agentes` temporal si lo justifica).
10. Crear otro fichero y comprobar que su grupo es `agentes`.
11. Cambiar grupo de ese fichero a `mortadelo`.
12. Como `root`, crear `pistolez` (fuera de `agentes`).
13. Como `filemon` (sin `sudo`), añadir `pistolez` a `agentes` (`gpasswd -a`).
14. Como `root`, crear `/expedientes` y pasarlo a `filemon` (`chown filemon /expedientes`; errata `chgrp` en PDF original). Como `filemon`, `chgrp agentes /expedientes`.
15. Como `filemon`, expulsar a `pistolez` de `agentes` (`gpasswd -d`).

## Parte 2 · Permisos (pasos 16-21)
16. Como `filemon`, crear `/expedientes/ficherosecreto` (`"sospechamos que pistolez es un agente infiltrado, por ello el super le ha apartado"`) y revisar `ls -l`.
17. Como `pistolez`, probar `ls`, `cd` y `cat` sobre `/expedientes` y explicar por qué puede.
18. Retirar permisos a otros (restaurando cada vez) y probar `pistolez`/`mortadelo`: a) `o-r` en fichero (falla también `mortadelo` por ser grupo `filemon`); b) `o-r` en directorio (`cat` sí, `ls` no); c) `o-x` en directorio (`pistolez` no, `mortadelo` sí por grupo `agentes`).
19. `chgrp agentes` y `chmod o-r` en `ficherosecreto`: `mortadelo` lee, `pistolez` no.
20. Crear `/expedientes/Sanchez` (grupo `agentes`, `o-rwx`, `g+w`), escribir como `mortadelo`, quitar `g-w` y comprobar solo lectura.
21. Comparar `o-x` vs `o-r` en `/expedientes` con `pistolez` (errata del PDF original que menciona a `ofelia` antes de crearla).

## Parte 3 · Grupo temporal y acceso selectivo (pasos 22-24)
22. Crear `ofelia` (fuera de `agentes`).
23. `ofelia` falla en `newgrp agentes` sin clave; `filemon` pone clave (`gpasswd agentes`); `ofelia` entra con `newgrp agentes` y lee `ficherosecreto` (idealmente con `o-r` en `ficherosecreto`).
24. Crear `/expedientes/expedientePaOfelia`, cambiar clave de `agentes` (verificar que falla la antigua), poner `o=x` en `/expedientes`, `o+r` en `expedientePaOfelia` y `o-r` en `ficherosecreto`: `ofelia` hace `cat` pero `ls` da Permiso denegado.

## Parte 4 · `setuid` y `setgid` (pasos 25-30 — OPCIONAL: "¡Sólo si se puede compilar!")
25. `chmod 700 /expedientes`, compilar `manipular.cc` -> `/home/filemon/manipular` (`755`).
26. `ofelia` ejecuta `/home/filemon/manipular leer /expedientes/ficherosecreto` -> **falla** (`No tienes permiso`).
27. `filemon` activa `setuid` (`chmod u+s manipular`; errata `chmod uts` en PDF original).
28. `ofelia` repite comando -> **ahora sí lee**.
29. `chgrp agentes manipular`, `chmod u-s,g+s manipular`, `chmod 070 /expedientes` -> `ofelia` **sí lee** por `setgid` (GID efectivo `agentes`; errata `GUI` en PDF original).
30. `chmod u+s manipular` (con `g+s` activo y `/expedientes` en `070`) -> `ofelia` **no puede leer** porque EUID=`filemon` (propietario) aplica permisos `---` e ignora los de grupo `rwx`.
