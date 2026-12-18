import { RuntimeResourceRegistry } from '@document-parser/shared-infrastructure';
import { MongoTemplateRepository } from '@document-parser/template-management';
import {
  buildTemplateClassificationRuntimeFromEnv,
  buildWorkerRuntimeBootstrapFromEnv
} from '../../src/config/runtime.config';

describe('worker runtime bootstrap config', () => {
  const originalEnv = process.env;

  beforeEach(() => {
    process.env = { ...originalEnv };
  });

  afterAll(() => {
    process.env = originalEnv;
  });

  it('falls back to local adapters when OTLP mode is enabled without endpoint', () => {
    process.env.DOCUMENT_PARSER_RUNTIME_MODE = 'memory';
    process.env.OBSERVABILITY_MODE = 'otlp';
    delete process.env.OTEL_EXPORTER_OTLP_ENDPOINT;

    const warnSpy = jest.spyOn(console, 'warn').mockImplementation(() => {});

    const bootstrap = buildWorkerRuntimeBootstrapFromEnv();

    expect(bootstrap.overrides.logging).toBeUndefined();
    expect(bootstrap.overrides.metrics).toBeUndefined();
    expect(bootstrap.overrides.tracing).toBeUndefined();
    expect(bootstrap.runtimeResources).toBeInstanceOf(RuntimeResourceRegistry);
    expect(warnSpy).toHaveBeenCalledWith(
      'Missing OTEL_EXPORTER_OTLP_ENDPOINT. Falling back to local adapters.'
    );

    warnSpy.mockRestore();
  });

  it('exposes real listener runtime settings and closable resources', () => {
    process.env.DOCUMENT_PARSER_RUNTIME_MODE = 'real';
    process.env.MONGODB_URI = 'mongodb://localhost:27017/document-parser';
    process.env.RABBITMQ_URL = 'amqp://guest:guest@localhost:5672';
    process.env.RABBITMQ_QUEUE_PROCESSING_REQUESTED = 'document-processing.requested';
    process.env.MINIO_ENDPOINT = 'localhost';
    process.env.MINIO_PORT = '9000';
    process.env.MINIO_USE_SSL = 'false';
    process.env.MINIO_ACCESS_KEY = 'minio';
    process.env.MINIO_SECRET_KEY = 'minio123';

    const bootstrap = buildWorkerRuntimeBootstrapFromEnv();

    expect(bootstrap.mode).toBe('real');
    expect(bootstrap.listenerRuntime).toEqual({
      mode: 'real',
      queueName: 'document-processing.requested',
      rabbitMqUrl: 'amqp://guest:guest@localhost:5672'
    });
    expect(bootstrap.runtimeResources).toBeInstanceOf(RuntimeResourceRegistry);
    expect(bootstrap.overrides.templates).toBeInstanceOf(MongoTemplateRepository);
    expect(bootstrap.overrides.templateClassificationRuntime).toEqual({ mode: 'disabled' });
  });

  it('parses TEMPLATE_CLASSIFICATION_MODE with disabled as default', () => {
    expect(buildTemplateClassificationRuntimeFromEnv({})).toEqual({ mode: 'disabled' });
    expect(buildTemplateClassificationRuntimeFromEnv({ TEMPLATE_CLASSIFICATION_MODE: ' Optional ' })).toEqual({
      mode: 'optional'
    });
    expect(buildTemplateClassificationRuntimeFromEnv({ TEMPLATE_CLASSIFICATION_MODE: 'required' })).toEqual({
      mode: 'required'
    });
    expect(() => buildTemplateClassificationRuntimeFromEnv({ TEMPLATE_CLASSIFICATION_MODE: 'always' })).toThrow(
      'Invalid TEMPLATE_CLASSIFICATION_MODE'
    );
  });

  it('uses the template classification mode in memory mode too', () => {
    process.env.DOCUMENT_PARSER_RUNTIME_MODE = 'memory';
    process.env.TEMPLATE_CLASSIFICATION_MODE = 'optional';

    expect(buildWorkerRuntimeBootstrapFromEnv().overrides.templateClassificationRuntime).toEqual({ mode: 'optional' });
  });
});
