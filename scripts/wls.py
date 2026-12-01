#!/usr/bin/env python3
"""Compila y despliega en un WebLogic local un proyecto web de IntelliJ sin Maven ni Gradle.

El proyecto se describe con lo que IntelliJ ya guarda en `.idea/`: el módulo, sus
bibliotecas y el artefacto `exploded-war`. Así el WAR sale igual al del IDE sin
mantener una segunda lista de jars.

    wls.py build  [proyecto]   compila y arma el WAR fuera del proyecto
    wls.py deploy [proyecto]   build y redespliegue de la aplicación ya registrada en el dominio
    wls.py start               arranca el servidor con el depurador en DEBUG_PORT
    wls.py stop                detiene el servidor
    wls.py restart             lo detiene y lo arranca de nuevo
    wls.py status              dice si el servidor atiende
    wls.py log                 sigue la salida del servidor

Variables: DOMAIN_HOME (dominio), DEBUG_PORT (JDWP, 8453), WLS_APP (nombre del
despliegue, por defecto el del módulo). El dominio corre con su propio Java, el de
`setDomainEnv.sh`; el proyecto se compila con el que mise resuelve en su carpeta.
"""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path

DOMAIN_HOME = Path(
    os.environ.get("DOMAIN_HOME", "~/Apps/weblogic/wls1412/user_projects/domains/base_domain")
).expanduser()
DEBUG_PORT = int(os.environ.get("DEBUG_PORT", "8453"))
CACHE = Path(os.environ.get("XDG_CACHE_HOME", "~/.cache")).expanduser() / "nvim-weblogic"
START_TIMEOUT = 300


class Failure(Exception):
    pass


def say(message: str) -> None:
    print(f"[wls] {message}", flush=True)


# ── Proyecto de IntelliJ ────────────────────────────────────────────────────


@dataclass
class Project:
    root: Path
    module: str
    sources: list[Path]
    libraries: dict[str, list[Path]]
    module_libraries: list[str]
    web_roots: list[Path]
    artifact: ET.Element
    target: str | None

    @classmethod
    def load(cls, root: Path) -> "Project":
        idea = root / ".idea"
        artifacts = [
            artifact
            for path in sorted((idea / "artifacts").glob("*.xml"))
            for artifact in ET.parse(path).getroot().iter("artifact")
            if artifact.get("type") == "exploded-war"
        ]
        if len(artifacts) != 1:
            raise Failure(f"{root}: se esperaba un artefacto exploded-war en .idea/artifacts y hay {len(artifacts)}")
        artifact = artifacts[0]

        outputs = [e.get("name") for e in artifact.iter("element") if e.get("id") == "module-output"]
        if len(outputs) != 1:
            raise Failure(f"el artefacto empaqueta {len(outputs)} módulos; solo se admite uno")
        module = outputs[0]

        def expand(url: str, module_dir: Path) -> Path:
            path = url.replace("$PROJECT_DIR$", str(root)).replace("$MODULE_DIR$", str(module_dir))
            return Path(path.removeprefix("jar://").removeprefix("file://").removesuffix("!/"))

        iml = next(
            (
                expand(m.get("filepath"), root)
                for m in ET.parse(idea / "modules.xml").getroot().iter("module")
                if Path(m.get("filepath")).stem == module
            ),
            None,
        )
        if iml is None:
            raise Failure(f"el módulo {module} no está en .idea/modules.xml")
        module_xml = ET.parse(iml).getroot()

        libraries = {}
        for path in sorted((idea / "libraries").glob("*.xml")):
            library = ET.parse(path).getroot().find("library")
            libraries[library.get("name")] = [expand(r.get("url"), root) for r in library.findall("CLASSES/root")]

        compiler = idea / "compiler.xml"
        level = ET.parse(compiler).getroot().find(".//bytecodeTargetLevel") if compiler.exists() else None
        return cls(
            root=root,
            module=module,
            sources=[
                expand(f.get("url"), iml.parent)
                for f in module_xml.iter("sourceFolder")
                if f.get("isTestSource") != "true"
            ],
            libraries=libraries,
            module_libraries=[
                e.get("name")
                for e in module_xml.iter("orderEntry")
                if e.get("type") == "library" and e.get("level") == "project"
            ],
            web_roots=[expand(r.get("url"), iml.parent) for r in module_xml.findall(".//webroots/root")],
            artifact=artifact,
            target=level.get("target") if level is not None else None,
        )

    def javac(self) -> str:
        """El JDK que mise fija para el proyecto: el mismo con el que compila el IDE."""
        mise = shutil.which("mise")
        if mise:
            where = subprocess.run([mise, "where", "java"], cwd=self.root, capture_output=True, text=True)
            if where.returncode == 0:
                return str(Path(where.stdout.strip()) / "bin" / "javac")
        return "javac"


def compile_classes(project: Project, classes: Path) -> None:
    classes.mkdir(parents=True)
    sources = [str(p) for src in project.sources for p in sorted(src.rglob("*.java"))]
    classpath = [str(jar) for name in project.module_libraries for jar in project.libraries[name]]
    # -g: sin él el depurador no muestra variables locales.
    options = ["-d", str(classes), "-cp", os.pathsep.join(classpath), "-encoding", "UTF-8", "-g", "-nowarn"]
    if project.target:
        options += ["-source", project.target, "-target", project.target]
    javac = project.javac()
    with tempfile.NamedTemporaryFile("w", suffix=".args") as argfile:
        argfile.write("\n".join(f'"{s}"' for s in sources))
        argfile.flush()
        say(f"compilando {len(sources)} fuentes con {javac}")
        if subprocess.run([javac, *options, f"@{argfile.name}"]).returncode != 0:
            raise Failure("la compilación falló")
    for src in project.sources:
        for path in src.rglob("*"):
            if path.is_file() and path.suffix != ".java" and path.name != ".DS_Store":
                target = classes / path.relative_to(src)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)


def assemble(project: Project, element: ET.Element, target: Path, classes: Path) -> None:
    """Recorre el árbol del artefacto tal como lo define IntelliJ."""
    kind = element.get("id")
    if kind in ("root", "directory"):
        here = target / element.get("name") if kind == "directory" else target
        here.mkdir(parents=True, exist_ok=True)
        for child in element.findall("element"):
            assemble(project, child, here, classes)
    elif kind == "module-output":
        shutil.copytree(classes, target, dirs_exist_ok=True)
    elif kind == "library":
        for jar in project.libraries[element.get("name")]:
            shutil.copy2(jar, target / jar.name)
    elif kind == "javaee-facet-resources":
        for web_root in project.web_roots:
            shutil.copytree(web_root, target, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".DS_Store"))
    else:
        raise Failure(f"elemento de artefacto no soportado: {kind}")


def build(project: Project) -> Path:
    work = CACHE / project.root.name
    shutil.rmtree(work, ignore_errors=True)
    classes, exploded = work / "classes", work / "exploded"
    compile_classes(project, classes)
    assemble(project, project.artifact.find("root"), exploded, classes)
    war = work / f"{project.module}.war"
    with zipfile.ZipFile(war, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(exploded.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(exploded))
    say(f"WAR listo: {war}")
    return war


# ── Dominio de WebLogic ─────────────────────────────────────────────────────


def out_log() -> Path:
    return DOMAIN_HOME / "servers" / "AdminServer" / "logs" / "admin.out"


def server_pid() -> str | None:
    found = subprocess.run(["pgrep", "-f", "weblogic.Name=AdminServer"], capture_output=True, text=True)
    return found.stdout.split()[0] if found.stdout.split() else None


def listening() -> bool:
    with socket.socket() as probe:
        probe.settimeout(1)
        return probe.connect_ex(("127.0.0.1", 7001)) == 0


def start() -> None:
    if server_pid():
        say("el servidor ya está corriendo")
        return
    log = out_log()
    log.parent.mkdir(parents=True, exist_ok=True)
    jdwp = f"-agentlib:jdwp=transport=dt_socket,server=y,suspend=n,address=127.0.0.1:{DEBUG_PORT}"
    env = {**os.environ, "JAVA_OPTIONS": f"{os.environ.get('JAVA_OPTIONS', '')} {jdwp}".strip()}
    with open(log, "w") as output:
        subprocess.Popen(
            [str(DOMAIN_HOME / "startWebLogic.sh")],
            cwd=DOMAIN_HOME,
            env=env,
            stdout=output,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
    say(f"arrancando; salida en {log}")
    deadline = time.monotonic() + START_TIMEOUT
    while time.monotonic() < deadline:
        time.sleep(2)
        if "Server state changed to RUNNING" in log.read_text(errors="replace"):
            say(f"RUNNING en http://localhost:7001, depurador en el puerto {DEBUG_PORT}")
            return
        if not server_pid():
            raise Failure(f"el servidor terminó antes de quedar RUNNING; revisa {log}")
    raise Failure(f"sin RUNNING tras {START_TIMEOUT} s; revisa {log}")


def stop() -> None:
    if not server_pid():
        say("el servidor no está corriendo")
        return
    subprocess.run([str(DOMAIN_HOME / "bin" / "stopWebLogic.sh")], cwd=DOMAIN_HOME)
    deadline = time.monotonic() + 60
    while server_pid() and time.monotonic() < deadline:
        time.sleep(1)
    if server_pid():
        raise Failure("el servidor sigue vivo tras stopWebLogic.sh")
    say("servidor detenido")


# Corre dentro de WLST (Jython 2). Sin credenciales: desde la carpeta del dominio
# `connect` usa el boot.properties del servidor, igual que stopWebLogic.sh.
REDEPLOY = """
import sys
name, war = sys.argv[1], sys.argv[2]
connect(url='t3://localhost:7001', adminServerName='AdminServer')
if cmo.lookupAppDeployment(name) is None:
    raise SystemExit('la aplicacion ' + name + ' no esta registrada en el dominio')
progress = redeploy(name, appPath=war, upload='true')
outcome = progress.getState()
disconnect()
if outcome != 'completed':
    raise SystemExit('despliegue en estado ' + outcome)
"""


def redeploy(name: str, war: Path) -> None:
    if not listening():
        raise Failure("el servidor no atiende en el puerto 7001; arráncalo primero")
    with tempfile.NamedTemporaryFile("w", suffix=".py") as script:
        script.write(REDEPLOY)
        script.flush()
        # setDomainEnv.sh fija el Java del dominio aunque el entorno traiga el del proyecto.
        command = (
            f'. "{DOMAIN_HOME}/bin/setDomainEnv.sh" >/dev/null && cd "{DOMAIN_HOME}" && '
            f'exec "$JAVA_HOME/bin/java" -classpath "$FMWCONFIG_CLASSPATH" weblogic.WLST '
            f'"{script.name}" "{name}" "{war}"'
        )
        say(f"redesplegando {name}")
        if subprocess.run(["bash", "-c", command], stdin=subprocess.DEVNULL).returncode != 0:
            raise Failure("el redespliegue falló")
    say(f"{name} desplegado")


# ── CLI ─────────────────────────────────────────────────────────────────────


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["build", "deploy", "start", "stop", "restart", "status", "log"])
    parser.add_argument("project", nargs="?", default=".", type=Path)
    args = parser.parse_args()
    try:
        if args.command in ("build", "deploy"):
            project = Project.load(args.project.resolve())
            war = build(project)
            if args.command == "deploy":
                redeploy(os.environ.get("WLS_APP", project.module), war)
        elif args.command == "start":
            start()
        elif args.command == "stop":
            stop()
        elif args.command == "restart":
            stop()
            start()
        elif args.command == "status":
            say("atiende en el puerto 7001" if listening() else "detenido")
        else:
            os.execvp("tail", ["tail", "-n", "200", "-F", str(out_log())])
    except Failure as failure:
        say(f"ERROR: {failure}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
