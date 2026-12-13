-- Devuelve región, valor, región, valor... desde el contador que lleva el feature-job.
return redis.call("HGETALL", "metrics:bad_records_total")
