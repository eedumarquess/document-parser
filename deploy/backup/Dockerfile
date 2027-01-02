FROM restic/restic:0.20.0 AS restic

# The same version of the database, for mongodump and mongorestore.
FROM mongo:7.0
COPY --from=restic /usr/bin/restic /usr/local/bin/restic
COPY --chmod=755 backup.sh /usr/local/bin/backup
ENV RESTIC_CACHE_DIR=/state/cache
ENTRYPOINT ["backup"]
CMD ["schedule"]
