# Nota Aberta (fork pablomagalhaes/notaaberta). Para subir com banco persistente, veja docker-compose.yml.
#
# 1º estágio: compila o motor OFICIAL da Receita Federal (MIT) num commit fixo, sem tocar no código
# dele, e gera o SQLite das tabelas pelo flyway deles. Atualizar o motor = trocar RTC_COMMIT (e a
# versão em README.md) num PR; o teste de paridade (tests/, RTC_MOTOR_REAL) roda contra o jar novo.
# 2º estágio: JRE + python3 para a porta (servidor.py; o python3-minimal não traz json nem http.server). Raiz só leitura: o banco é aberto em modo
# ro pelo próprio perfil `offline` do motor; o Java escreve só em /tmp.
#
#   docker build -t nota-aberta .
#   docker run --rm -p 8080:8080 --read-only --tmpfs /tmp nota-aberta
# Java 25: exigido pelo motor a partir da 1.7.0 (Spring Boot 4.1.2).
FROM maven:3.9-eclipse-temurin-25@sha256:93b8a14ea2f412782e4e842651273b4d903e35cc496284f178fbbe2d67d00976 AS motor
ARG RTC_REPO=https://github.com/ReceitaFederal/calculadora-rtc-regime-regular.git
# Release 1.7.3 (tag 1.7.3, 26/11/2026, banco V0074). A versão inicial registrada na Portaria Cotec nº 342/2026
# era a 1.6.1 (150cccbe414d4a5edea703e4f7a424af5aa222c7). Trocar por outro exige rodar a paridade
# (RTC_MOTOR_REAL=http://127.0.0.1:8081 pytest tests/); tests/ confere o valor.
ARG RTC_COMMIT=354241487cc78173aa4836084b4a29c4da29d353
WORKDIR /src
RUN git init -q . && git remote add origin "$RTC_REPO" \
 && git fetch -q --depth 1 origin "$RTC_COMMIT" && git checkout -q FETCH_HEAD \
 && test "$(git rev-parse HEAD)" = "$RTC_COMMIT"
RUN mkdir -p calculadora/db \
 && mvn -q -B flyway:migrate -Dflyway.configFiles=./flyway/flyway-pro.conf \
 && mvn -q -B -DskipTests package \
 && cp target/api-regime-geral.jar /src/motor.jar
# O driver SQLite extrai a biblioteca nativa em /tmp na partida, e /tmp montado `noexec` (o
# `--tmpfs` do Docker é assim) dá UnsatisfiedLinkError e o motor não sobe. Extraída aqui, ela fica
# na raiz só leitura e o driver a carrega por org.sqlite.lib.path (RTC_JAVA_OPTS).
RUN mkdir -p /tmp/x /src/native && cd /tmp/x \
 && LIB=$(jar tf /src/motor.jar | grep -m1 'BOOT-INF/lib/sqlite-jdbc-.*\.jar$') \
 && jar xf /src/motor.jar "$LIB" && jar xf "$LIB" "org/sqlite/native/Linux/$(uname -m)/libsqlitejdbc.so" \
 && cp "org/sqlite/native/Linux/$(uname -m)/libsqlitejdbc.so" /src/native/ && rm -rf /tmp/x

# 2º motor: DANFSe Service da Receita (Go, MIT), commit registrado na Portaria Cotec 342/2026 (art. 2º, § 1º, III, b).
# Gera o PDF oficial da NFS-e a partir do XML. Compila estático (CGO_ENABLED=0) e roda ao lado, em 127.0.0.1:8093.
FROM golang:1.27.1@sha256:162be5298a40ed317005c8339c6de4d10d3eef336d66dc8e9259b03ab9d3a6d2 AS danfse
ARG DANFSE_REPO=https://github.com/ReceitaFederal/calculadora-rtc-gerador-danfse.git
ARG DANFSE_COMMIT=8d79e6b2f7fad6375340afcb51c85ed370c64a14
WORKDIR /src
# Patch nosso (patches/): a "Descrição do Serviço" respeita as quebras de linha digitadas, que o leiaute nacional
# aceita (TSStringComQuebraDeLinha) e o gerador juntava numa linha só. Não muda XML nem valores, só o desenho do PDF.
COPY patches/danfse-quebra-de-linha.patch /tmp/
RUN git init -q . && git remote add origin "$DANFSE_REPO" \
 && git fetch -q --depth 1 origin "$DANFSE_COMMIT" && git checkout -q FETCH_HEAD \
 && test "$(git rev-parse HEAD)" = "$DANFSE_COMMIT" \
 && git apply /tmp/danfse-quebra-de-linha.patch \
 && CGO_ENABLED=0 go build -o /src/danfse-service ./cmd/danfse

FROM eclipse-temurin:25-jre-noble@sha256:f3dd0838e69b881cc382237d5901e74ae3705b1056ad964b2e0e523b174fef99
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-venv tzdata \
 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /tmp/requirements.txt
RUN python3 -m venv /venv && /venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt
# -XX:-UseBASE64Intrinsics: mitigação do aviso de segurança do OpenJDK de 17/11/2026 (motor 1.7.1).
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8080 \
    RTC_JAR=/rtc/motor.jar RTC_DIR=/rtc RTC_DANFSE=/rtc/danfse-service TZ=America/Sao_Paulo \
    RTC_JAVA_OPTS="-XX:-UseBASE64Intrinsics -XX:+UseSerialGC -Xmx160m -Xss512k -XX:MaxMetaspaceSize=160m -XX:ReservedCodeCacheSize=48m -XX:TieredStopAtLevel=1 -Djava.io.tmpdir=/tmp -Dorg.sqlite.lib.path=/rtc/native -Dorg.sqlite.lib.name=libsqlitejdbc.so"
COPY --from=motor /src/motor.jar /rtc/motor.jar
COPY --from=motor /src/calculadora/db/calculadora-pro.db /rtc/calculadora/db/calculadora-pro.db
COPY --from=motor /src/native/libsqlitejdbc.so /rtc/native/libsqlitejdbc.so
COPY --from=motor /src/LICENSE /rtc/LICENSE-receita-federal
COPY --from=danfse /src/danfse-service /rtc/danfse-service
WORKDIR /app
COPY *.py planos.json sefaz_nfe.json sefaz_nfce.json icp-brasil-raizes.pem ./
COPY web ./web
# /data: banco SQLite das contas (volume). Criado aqui com o dono certo: volume novo herda a permissão.
RUN mkdir -p /data && chown 10001:10001 /data
VOLUME /data
USER 10001
EXPOSE 8080
CMD ["/venv/bin/python", "servidor.py"]
