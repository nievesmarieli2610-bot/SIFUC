FROM alpine:3.21

RUN apk add --no-cache bash mariadb-client openssl gzip

COPY backup.sh /usr/local/bin/fundaprofaces-backup
COPY restore.sh /usr/local/bin/fundaprofaces-restore
RUN chmod 0555 /usr/local/bin/fundaprofaces-backup /usr/local/bin/fundaprofaces-restore

ENTRYPOINT ["/usr/local/bin/fundaprofaces-backup"]
