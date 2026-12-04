# Infraestructura Docker

Las definiciones ejecutables están en la raíz del repositorio para que funcionen con los
comandos convencionales:

- `Dockerfile`: imagen Python 3.11, dependencias bloqueadas y usuario no privilegiado.
- `compose.yaml`: servicio `app` y volumen persistente `pantheon-data`.
- `.dockerignore`: evita copiar secretos, entornos virtuales y datos generados.

El comando actual realiza una comprobación de infraestructura y termina. Por ello no se
configura un healthcheck ni una política de reinicio: ambos tendrán sentido cuando exista
un proceso de larga duración. No se han añadido bases de datos externas, colas ni cachés.
