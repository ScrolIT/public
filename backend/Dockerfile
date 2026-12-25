# ---- build ----
# 빌드 스테이지는 빌더의 네이티브 아키텍처에 고정한다. bootJar 결과물은
# 아키텍처 중립이므로, arm64 이미지를 만들 때도 QEMU 에뮬레이션 없이
# x86_64 러너에서 그대로 돌아간다. 런타임 스테이지만 대상 아키텍처를 따른다.
FROM --platform=$BUILDPLATFORM eclipse-temurin:17-jdk AS build
WORKDIR /workspace

# 의존성 레이어를 소스와 분리해서 캐시가 코드 수정마다 깨지지 않게 한다.
COPY gradle gradle
COPY gradlew settings.gradle.kts build.gradle.kts ./
RUN chmod +x gradlew && ./gradlew --no-daemon dependencies || true

COPY src src
RUN ./gradlew --no-daemon clean bootJar -x test

# ---- run ----
FROM eclipse-temurin:17-jre
WORKDIR /app
COPY --from=build /workspace/build/libs/*.jar app.jar
EXPOSE 8080
ENTRYPOINT ["java", "-jar", "/app/app.jar"]
