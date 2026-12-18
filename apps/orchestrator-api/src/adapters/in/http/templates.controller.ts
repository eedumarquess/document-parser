import { Body, Controller, Get, HttpCode, HttpStatus, Param, Post, Put, Query, Req, Res } from '@nestjs/common';
import {
  ApiBadRequestResponse,
  ApiBody,
  ApiConflictResponse,
  ApiCreatedResponse,
  ApiForbiddenResponse,
  ApiNotFoundResponse,
  ApiOkResponse,
  ApiOperation,
  ApiParam,
  ApiQuery,
  ApiTags
} from '@nestjs/swagger';
import type { TemplateStatus, TemplateVersionDefinition } from '@document-parser/template-management';
import type { Request, Response } from 'express';
import { TemplateAdministrationService } from '../../../application/services/template-administration.service';
import { createValidationHttpException, toHttpException } from './http-errors';
import { resolveHttpRequestContext } from './request-context';
import { ApiOptionalRequestContextHeaders } from './swagger.decorators';
import {
  ClassifyTemplateRequestDto,
  CreateTemplateRequestDto,
  HttpErrorResponseDto,
  TemplateMatchResponseDto,
  TemplateResponseDto,
  TemplateVersionDefinitionDto
} from './swagger.models';

const TEMPLATE_STATUSES: readonly TemplateStatus[] = ['ACTIVE', 'ARCHIVED'];

const parseStatus = (raw: string | undefined): TemplateStatus | undefined => {
  if (raw === undefined || raw === '') {
    return undefined;
  }
  if (!(TEMPLATE_STATUSES as readonly string[]).includes(raw)) {
    throw createValidationHttpException('Invalid template status filter', {
      field: 'status',
      acceptedValues: TEMPLATE_STATUSES,
      receivedValue: raw
    });
  }
  return raw as TemplateStatus;
};

const parseVersion = (raw: string): number => {
  const version = Number(raw);
  if (!Number.isInteger(version) || version < 1) {
    throw createValidationHttpException('Template version must be a positive integer', {
      field: 'version',
      receivedValue: raw
    });
  }
  return version;
};

const asObject = (body: unknown): Record<string, unknown> =>
  body !== null && typeof body === 'object' && !Array.isArray(body) ? (body as Record<string, unknown>) : {};

@ApiTags('Templates')
@ApiOptionalRequestContextHeaders()
@Controller('/v1/templates')
export class TemplatesController {
  public constructor(private readonly templates: TemplateAdministrationService) {}

  @Post()
  @ApiOperation({ summary: 'Create a template, optionally with its first DRAFT version (OWNER only)' })
  @ApiBody({ type: CreateTemplateRequestDto })
  @ApiCreatedResponse({ type: TemplateResponseDto })
  @ApiBadRequestResponse({ type: HttpErrorResponseDto })
  @ApiForbiddenResponse({ type: HttpErrorResponseDto })
  @ApiConflictResponse({ type: HttpErrorResponseDto })
  public async create(@Body() body: unknown, @Req() request: Request, @Res({ passthrough: true }) response: Response) {
    const { actor, traceId } = resolveHttpRequestContext(request, response);
    const input = asObject(body);
    try {
      return await this.templates.create(
        {
          name: input.name as string,
          description: input.description as string | undefined,
          documentType: input.documentType as string | undefined,
          draft: input.draft as TemplateVersionDefinition | undefined
        },
        actor,
        traceId
      );
    } catch (error) {
      throw toHttpException(error);
    }
  }

  @Get()
  @ApiOperation({ summary: 'List templates (OWNER or OPERATOR)' })
  @ApiQuery({ name: 'status', required: false, enum: TEMPLATE_STATUSES })
  @ApiOkResponse({ type: [TemplateResponseDto] })
  @ApiBadRequestResponse({ type: HttpErrorResponseDto })
  public async list(
    @Query('status') status: string | undefined,
    @Req() request: Request,
    @Res({ passthrough: true }) response: Response
  ) {
    const { actor } = resolveHttpRequestContext(request, response);
    const parsedStatus = parseStatus(status);
    try {
      return await this.templates.list(parsedStatus, actor);
    } catch (error) {
      throw toHttpException(error);
    }
  }

  @Post('classify')
  @HttpCode(HttpStatus.OK)
  @ApiOperation({ summary: 'Dry-run: classify a text against published templates without creating a job' })
  @ApiBody({ type: ClassifyTemplateRequestDto })
  @ApiOkResponse({ type: TemplateMatchResponseDto })
  @ApiBadRequestResponse({ type: HttpErrorResponseDto })
  public async classify(@Body() body: unknown, @Req() request: Request, @Res({ passthrough: true }) response: Response) {
    const { actor } = resolveHttpRequestContext(request, response);
    try {
      return await this.templates.classify(asObject(body).text, actor);
    } catch (error) {
      throw toHttpException(error);
    }
  }

  @Get(':templateId')
  @ApiOperation({ summary: 'Get a template with all its versions (OWNER or OPERATOR)' })
  @ApiParam({ name: 'templateId' })
  @ApiOkResponse({ type: TemplateResponseDto })
  @ApiNotFoundResponse({ type: HttpErrorResponseDto })
  public async get(
    @Param('templateId') templateId: string,
    @Req() request: Request,
    @Res({ passthrough: true }) response: Response
  ) {
    const { actor } = resolveHttpRequestContext(request, response);
    try {
      return await this.templates.get(templateId, actor);
    } catch (error) {
      throw toHttpException(error);
    }
  }

  @Put(':templateId/draft')
  @ApiOperation({ summary: 'Create or replace the DRAFT version of a template (OWNER only)' })
  @ApiParam({ name: 'templateId' })
  @ApiBody({ type: TemplateVersionDefinitionDto })
  @ApiOkResponse({ type: TemplateResponseDto })
  @ApiBadRequestResponse({ type: HttpErrorResponseDto })
  @ApiForbiddenResponse({ type: HttpErrorResponseDto })
  @ApiNotFoundResponse({ type: HttpErrorResponseDto })
  @ApiConflictResponse({ type: HttpErrorResponseDto })
  public async saveDraft(
    @Param('templateId') templateId: string,
    @Body() body: unknown,
    @Req() request: Request,
    @Res({ passthrough: true }) response: Response
  ) {
    const { actor, traceId } = resolveHttpRequestContext(request, response);
    try {
      return await this.templates.saveDraft(templateId, body as TemplateVersionDefinition, actor, traceId);
    } catch (error) {
      throw toHttpException(error);
    }
  }

  @Post(':templateId/versions/:version/publish')
  @HttpCode(HttpStatus.OK)
  @ApiOperation({ summary: 'Publish a DRAFT version; the previous PUBLISHED version becomes DEPRECATED (OWNER only)' })
  @ApiParam({ name: 'templateId' })
  @ApiParam({ name: 'version' })
  @ApiOkResponse({ type: TemplateResponseDto })
  @ApiBadRequestResponse({ type: HttpErrorResponseDto })
  @ApiForbiddenResponse({ type: HttpErrorResponseDto })
  @ApiNotFoundResponse({ type: HttpErrorResponseDto })
  @ApiConflictResponse({ type: HttpErrorResponseDto })
  public async publish(
    @Param('templateId') templateId: string,
    @Param('version') version: string,
    @Req() request: Request,
    @Res({ passthrough: true }) response: Response
  ) {
    const { actor, traceId } = resolveHttpRequestContext(request, response);
    const parsedVersion = parseVersion(version);
    try {
      return await this.templates.publish(templateId, parsedVersion, actor, traceId);
    } catch (error) {
      throw toHttpException(error);
    }
  }

  @Post(':templateId/archive')
  @HttpCode(HttpStatus.OK)
  @ApiOperation({ summary: 'Archive a template; it stops being used for classification (OWNER only)' })
  @ApiParam({ name: 'templateId' })
  @ApiOkResponse({ type: TemplateResponseDto })
  @ApiForbiddenResponse({ type: HttpErrorResponseDto })
  @ApiNotFoundResponse({ type: HttpErrorResponseDto })
  public async archive(
    @Param('templateId') templateId: string,
    @Req() request: Request,
    @Res({ passthrough: true }) response: Response
  ) {
    const { actor, traceId } = resolveHttpRequestContext(request, response);
    try {
      return await this.templates.archive(templateId, actor, traceId);
    } catch (error) {
      throw toHttpException(error);
    }
  }
}
