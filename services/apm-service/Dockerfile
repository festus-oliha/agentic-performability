# ---- build stage: compiles the service with Maven (downloads dependencies on your machine) ----
FROM maven:3.9-eclipse-temurin-21 AS build
WORKDIR /src
COPY pom.xml .
RUN mvn -B -q dependency:go-offline
COPY src ./src
RUN mvn -B -q package -DskipTests

# ---- runtime stage: small JRE image ----
FROM eclipse-temurin:21-jre-alpine
WORKDIR /app
COPY --from=build /src/target/apm-service.jar /app/apm-service.jar
# Small heap and serial GC keep each replica at roughly 150-200 MB, so many replicas fit on a laptop.
ENV JAVA_OPTS="-Xms64m -Xmx160m -XX:+UseSerialGC -Xss512k"
EXPOSE 8080
ENTRYPOINT ["sh", "-c", "exec java $JAVA_OPTS -jar /app/apm-service.jar"]
