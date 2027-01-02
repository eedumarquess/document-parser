# ADR 0006: Logs e status do job no lugar da observabilidade própria

- Status: decidido com o Eduardo em 2027-01-02 e implementado

## Contexto

O projeto tem um usuário. Mesmo assim, mantinha um exportador OTLP escrito à mão, uma cópia de toda a telemetria no MongoDB, um contexto operacional que a juntava por `traceId` e um painel HTML. A interface web só usava desse contexto o motivo da falha e o identificador da dead letter.

## Decisões

1. **Só logs**, em JSON, um por linha. Saem métricas, spans, OTLP e `telemetry_events`.
2. **O status do job responde o que aconteceu**: motivo, tentativas e dead letters. Saem o contexto operacional e o painel.
3. **A auditoria continua.** Ela é exigência, por causa dos dados de saúde, e não observabilidade. Não há mais rota que a mostre: consulte a coleção `audit_events`.
4. **Nada de duração estimada.** Os horários das tentativas e o `durationMs` do log são medidos.

## Consequências

- O contrato da API encolhe e o status do job cresce.
- Para investigar um problema, siga o `x-trace-id` nos logs e na coleção `audit_events`.
