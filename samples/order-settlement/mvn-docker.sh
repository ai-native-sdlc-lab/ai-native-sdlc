#!/bin/sh
# JDK와 Maven을 설치하지 않고 Docker로 빌드한다. 내려받은 의존성은 이 폴더의 .m2에 둔다.
# 다른 폴더를 쓰려면 M2_REPO에 절대 경로를 적는다.
# 예: ./mvn-docker.sh verify
set -eu
cd "$(dirname "$0")"
repo="${M2_REPO:-$PWD/.m2}"
mkdir -p "$repo"
exec docker run --rm --user "$(id -u):$(id -g)" \
  --volume "$PWD:/work" --volume "$repo:/m2" --workdir /work --env MAVEN_CONFIG=/tmp/.m2 \
  maven:3.9-eclipse-temurin-21 \
  mvn --batch-mode --no-transfer-progress -Dmaven.repo.local=/m2 "$@"
