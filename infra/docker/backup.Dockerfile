# syntax=docker/dockerfile:1
# Yedekleyici: veritabanıyla aynı sürüm pg_dump, restic (BSD-2) ve rclone (MIT).
FROM restic/restic:0.20.0@sha256:93999df80d4ac6cb148e82d2ef1fe6a81996f17ff535e772723538211b31555a AS restic
FROM rclone/rclone:1.76.1@sha256:62dae32d3bf7a5d665b6bdb184ae8a154f94a4ef3481de0172d9f25768166134 AS rclone

FROM postgres:18.7-trixie@sha256:6ffe8a1f493d046f17c6ba72238347d9b9c63bf90d1dd385ecee394942eaf8bc
COPY --from=restic /usr/bin/restic /usr/local/bin/restic
COPY --from=rclone /usr/local/bin/rclone /usr/local/bin/rclone
COPY infra/backup/backup.sh /backup.sh
# Birim ilk bağlandığında klasörün sahibini imajdan alır.
RUN mkdir /backup && chown postgres:postgres /backup
USER postgres
ENTRYPOINT ["bash", "/backup.sh"]
CMD ["run"]
