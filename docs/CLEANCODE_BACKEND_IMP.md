# Plan: Alineamiento con Cleancode y reducción de complejidad ciclomática.

## Decisiones tomadas

1. **Orden:** se empieza por la ola 1, en el orden de la tabla de la sección 4.
2. **Base de datos de pruebas:** PostgreSQL real, en contenedor y con pgvector, para el código que ejecuta SQL (Conocimiento y RAG y los repositorios).
3. **Script de mutación:** guardado en el repositorio como `scripts/mutate_files.sh`.
4. **Commits:** no se hace commit de cambios sueltos. Se hace commit solo cuando una feature queda completa (puerta de salida cumplida), agrupado en commits lógicos de esa feature.

## 1. Objetivo y umbral

Dejar **todas las funciones del backend con CRAP < 10**, trabajando **por feature** para tener resultados parciales rápidos.

```text
CRAP = CC² × (1 − cobertura)³ + CC
```

`CC` es la complejidad ciclomática. Con cobertura del 100 % el CRAP es igual a `CC`, y de ahí sale la regla práctica del plan:

- **CC ≥ 10:** ninguna prueba basta. La función **hay que dividirla** hasta `CC ≤ 9` y además cubrirla.
- **CC < 10:** se arregla **solo con pruebas** que cubran su comportamiento.

## 2. Diagnóstico

Backend completo: 1260 funciones medidas; **173 superan el umbral** (53 pasan de 30, 15 están entre 20 y 30 y 105 entre 10 y 20). **127 requieren dividirse y 46 se arreglan solo con pruebas.** El detalle de cada función está en el [anexo](#anexo-funciones-por-feature).

Otros datos de la misma medición, para trabajarlos junto al CRAP de cada feature:

- **Duplicación (`dryer`):** 81 pares con puntuación ≥ 0,8, 47 de ellos exactos (1,00).
- **Mutación (`mutator`):** unos 4370 sitios en total. Con la suite completa por mutante serían unas 7 horas, por eso la mutación se hace por archivo y con las pruebas que lo mencionan (paso 6 del ciclo).
- Los peores casos se concentran en código con cobertura casi nula: `migrate_json_to_postgres_if_needed` (CRAP 361, cobertura 1,8 %), `search_chunks_vector` (218), `search_chunks_trigram` (190) y `transcribe` de `whisper_cloud` (152).

Del análisis de mutación completo solo se llegó a medir un archivo (`ai/agent.py`: 26 muertos, 6 sobrevivientes, 3 sin cobertura de 35 sitios) antes de cancelarlo. El resto queda para el ciclo de cada feature.

## 3. Ciclo de trabajo por feature

Cada feature repite los mismos pasos. Una feature está cerrada solo cuando pasa la **puerta de salida**.

1. **Línea base.** Suite verde, cobertura LCOV nueva y `crapper` sobre los archivos de la feature. Se anota la lista de funciones ≥ 10.
2. **Fijar el comportamiento.** Antes de tocar nada, pruebas que llaman al código como lo hace su usuario (endpoint, función pública) y comprueban el resultado visible. Primero las funciones con cobertura < 50 %.
3. **Dividir.** Cada función con CC ≥ 10 se parte en funciones pequeñas, con la lógica de negocio en funciones puras y los bordes (HTTP, base de datos, disco) fuera. Un cambio de estructura por vez y la suite en verde entre cambios.
4. **Medir de nuevo.** `crapper` no debe mostrar ninguna función ≥ 10 en los archivos de la feature.
5. **Duplicación.** `dryer` sobre la feature: se eliminan los pares exactos (1,00) y se revisan los de 0,8 a 0,99, sin forzar abstracciones donde solo coincide la forma de los datos.
6. **Mutación.** `mutator` por archivo, con las pruebas que lo mencionan. Se matan los sobrevivientes con pruebas de comportamiento y se borra el código muerto o redundante cuando el mutante es equivalente.
7. **Cierre.** Suite completa en verde y cobertura global ≥ 85 %.

**Puerta de salida de una feature**

- `crapper`: ninguna función ≥ 10 en sus archivos.
- Suite completa en verde y cobertura global ≥ 85 %.
- `mutator`: 0 sobrevivientes en los archivos tocados, o los equivalentes documentados.
- `dryer`: sin pares exactos en sus archivos.
- Sin cambios de comportamiento: no se modifican endpoints ni formatos de respuesta.

**Commits.** Según `AGENTS.md`, no se hace commit ni push sin que se pida. Se propone **un commit por lote de 5 a 8 funciones** (pruebas primero, luego la división), en inglés y sin co-author, y solo cuando se apruebe.

## 4. Orden propuesto y resultados parciales

Primero las features pequeñas y con pruebas ya existentes, para tener cifras pronto. Después las grandes, que además necesitan decisiones previas.

| Ola | Feature | Funciones | A dividir | Solo pruebas | Pendientes al terminar |
|---|---|---:|---:|---:|---:|
| 1 | Generación de documentos Office y plantillas | 12 | 11 | 1 | 161 |
| 1 | Agente de documentos y borradores | 13 | 13 | 0 | 148 |
| 1 | Integraciones y MCP | 22 | 15 | 7 | 126 |
| 2 | Chat y capa de IA | 40 | 40 | 0 | 86 |
| 3 | Conocimiento y RAG | 11 | 7 | 4 | 75 |
| 3 | Transcripción | 38 | 24 | 14 | 37 |
| 3 | Núcleo, persistencia y arranque | 37 | 17 | 20 | 0 |

- **Ola 1 (47 funciones, el 27 %).** Features acotadas, con pruebas existentes (`test_features_docx_builders`, `test_api_document_agent`, `test_integrations_*`). Integraciones ya tiene una parte medida y con 100 % de mutantes muertos en el código de la GitHub App.
- **Ola 2 (40 funciones, acumulado 50 %).** Chat e IA: las 40 funciones son de CC alto pero ya tienen pruebas (cobertura de `ai/` alta), así que el trabajo es sobre todo dividir. El CRAP máximo es 38.
- **Ola 3 (86 funciones).** Las de mayor riesgo y esfuerzo, con decisiones previas (sección 5).

El orden es una propuesta: cualquier feature puede adelantarse si importa más.

## 5. Decisiones y riesgos por feature

**Documentos Office (ola 1).** Los generadores `docx` y `xlsx` son largos por naturaleza (muchas ramas de formato). Se divide por tipo de bloque y se comprueba con pruebas que abren el archivo generado, no con comparaciones de texto interno.

**Agente de documentos (ola 1).** `api/document_agent.py` es el archivo con más sitios de mutación (194). Se trabaja por función extraída para no mezclar con el CRAP de la feature.

**Integraciones y MCP (ola 1).** Incluye código de seguridad (`executor.py`, `mcp_policy.py`, lista blanca de herramientas). Aquí las pruebas de comportamiento van antes de dividir y no se relaja ninguna regla de autorización.

**Chat e IA (ola 2).** Hay que preservar el orden del flujo en streaming y los controles de inyección. Se divide en funciones puras (armado del mensaje, selección de proveedor, presupuesto) y se deja la E/S en los bordes.

**Conocimiento y RAG (ola 3).** Las búsquedas por vector y trigrama tienen cobertura de 3 %: no hay pruebas que las ejerzan. **Decidido:** base PostgreSQL real en contenedor con pgvector para las consultas SQL, porque un doble no comprueba la consulta, que es justo lo que hay que fijar. `migrate_json_to_postgres_if_needed` (CC 19, CRAP 361) debe partirse por etapa de migración y ser idempotente.

**Transcripción (ola 3).** Depende de servicios externos (Whisper en la nube, `ffmpeg`). Se prueba con respuestas simuladas del cliente HTTP y archivos de audio mínimos generados en la prueba. Las funciones de `whisper_cloud.py` y `ffmpeg_utils.py` son las de mayor CRAP.

**Núcleo y persistencia (ola 3).** Toca código de seguridad y arranque (`secret_store.get_secret`, `storage_credentials.delete_user_credential`, `storage_settings.save_app_settings`). Es el que más impacto tiene si algo falla, así que va el último, con las pruebas de comportamiento primero y sin cambiar el formato en disco ni el cifrado. `db/models.py` tiene dos `to_dict` con CRAP 63 y 57.

## 6. Entorno de medición

Las herramientas (`crapper`, `dryer`, `mutator`) están instaladas en Windows y en WSL. **Para mutación se usa WSL**, porque en Windows necesita enlaces simbólicos, y se mide sobre una copia del backend en el disco de Linux (el acceso a `/mnt/c` es lento):

- Entorno Python 3.12 en `~/venvs/funcassist`, creado con `uv` (el mismo Python del `Dockerfile`).
- Las pruebas necesitan `SECRET_KEY` y `PBKDF2_SALT`: se pasan valores desechables por variable de entorno, sin copiar el `.env` real.
- Cobertura: `coverage run --source=app -m pytest tests`, luego `coverage lcov -o target/coverage/python/lcov.info`, y `crapper --use-existing-coverage`.
- Mutación por archivo: `mutator --reuse-coverage --mutate-all --test-command "<pytest con las pruebas del archivo>" <archivo>`.

**Herramienta:** `scripts/mutate_files.sh` (ya en el repositorio) elige las pruebas de cada archivo, ejecuta `mutator` y devuelve un código de salida distinto de cero si queda algún sobreviviente o sitio sin cobertura. Se ejecuta desde `backend/` en WSL o Linux, con `PYTHON` apuntando al intérprete con las dependencias.

## 7. Qué no cubre este plan

- Las 4370 mutaciones de todo el backend: se atacan feature por feature dentro del ciclo.
- La duplicación con puntuación entre 0,8 y 0,99 que solo refleja la forma de los datos, que se revisa caso a caso.
- Cambios funcionales, de API o de formato de datos.

## Anexo: funciones por feature

Ordenadas por la suma de CRAP de cada feature. `Cobertura` es la de líneas de la función en la suite completa.

## Resumen por feature

| Feature | Funciones | Hay que dividirlas (CC ≥ 10) | Se arreglan con pruebas (CC < 10) | CRAP máx. | Suma CRAP |
|---|---:|---:|---:|---:|---:|
| Núcleo, persistencia y arranque | 37 | 17 | 20 | 89 | 1169 |
| Transcripción | 38 | 24 | 14 | 152 | 1157 |
| Conocimiento y RAG | 11 | 7 | 4 | 361 | 1040 |
| Chat y capa de IA | 40 | 40 | 0 | 38 | 702 |
| Integraciones y MCP | 22 | 15 | 7 | 49 | 382 |
| Generación de documentos Office y plantillas | 12 | 11 | 1 | 45 | 283 |
| Agente de documentos y borradores | 13 | 13 | 0 | 51 | 258 |
| **Total** | **173** | **127** | **46** | | |

### Núcleo, persistencia y arranque (`nucleo`)

| Función | Archivo | CC | Cobertura | CRAP |
|---|---|---:|---:|---:|
| `save_app_settings` | `core/storage_settings.py` | 10 | 7.7% | 89 |
| `delete_user_credential` | `core/storage_credentials.py` | 9 | 3.8% | 81 |
| `get_secret` | `core/secret_store.py` | 9 | 5.6% | 77 |
| `to_dict` | `db/models.py` | 30 | 66.7% | 63 |
| `to_dict` | `db/models.py` | 8 | 8.3% | 57 |
| `load_app_settings` | `core/storage_settings.py` | 17 | 48.1% | 57 |
| `get_database_url` | `core/settings.py` | 11 | 28.0% | 56 |
| `save_user_credential` | `core/storage_credentials.py` | 7 | 4.5% | 50 |
| `get_setting` | `core/storage_settings.py` | 7 | 5.9% | 48 |
| `rotate_secret` | `core/secret_store.py` | 7 | 6.2% | 47 |
| `validate_secret_access` | `core/secret_store.py` | 7 | 9.1% | 44 |
| `to_dict` | `db/models.py` | 7 | 10.0% | 43 |
| `create_app` | `main.py` | 14 | 50.0% | 38 |
| `delete_secret` | `core/secret_store.py` | 6 | 7.1% | 35 |
| `load_user_credential` | `core/storage_credentials.py` | 11 | 42.9% | 34 |
| `deserialize_setting_val` | `core/storage_settings.py` | 6 | 10.0% | 32 |
| `__aexit__` | `db/unit_of_work.py` | 6 | 10.0% | 32 |
| `serialize_setting_val` | `core/storage_settings.py` | 5 | 14.3% | 21 |
| `save_message` | `db/repositories/history_repository.py` | 20 | 97.4% | 20 |
| `to_dict` | `db/models.py` | 5 | 16.7% | 20 |
| `save_session` | `db/repositories/history_repository.py` | 19 | 100.0% | 19 |
| `handle_grounded_errors` | `api/middleware/error_handlers.py` | 18 | 100.0% | 18 |
| `list_user_credentials_info` | `core/storage_credentials.py` | 4 | 7.7% | 17 |
| `load_user_ai_settings` | `core/storage_ai.py` | 14 | 83.3% | 15 |
| `get_session_messages` | `db/repositories/history_repository.py` | 14 | 90.9% | 14 |
| `rollback` | `db/unit_of_work.py` | 4 | 16.7% | 13 |
| `_resolve_secret` | `core/storage.py` | 4 | 16.7% | 13 |
| `commit` | `db/unit_of_work.py` | 4 | 16.7% | 13 |
| `to_dict` | `db/models.py` | 10 | 67.9% | 13 |
| `migrate_paths_if_needed` | `core/migration.py` | 13 | 100.0% | 13 |
| `register` | `api/auth.py` | 12 | 92.9% | 12 |
| `update_me` | `api/auth.py` | 12 | 100.0% | 12 |
| `save_user_preferences` | `db/repositories/settings_repository.py` | 11 | 88.0% | 11 |
| `cors_origins` | `core/settings.py` | 6 | 50.0% | 10 |
| `set_setting` | `core/storage_settings.py` | 3 | 7.1% | 10 |
| `_load_secret_files` | `core/settings.py` | 5 | 41.7% | 10 |
| `migrate_chat_history_summary_if_needed` | `core/chat_history_migration.py` | 10 | 100.0% | 10 |

### Transcripción (`transcription`)

| Función | Archivo | CC | Cobertura | CRAP |
|---|---|---:|---:|---:|
| `transcribe` | `features/transcription/whisper_cloud.py` | 13 | 6.2% | 152 |
| `diarize` | `features/transcription/whisper_cloud.py` | 10 | 6.7% | 91 |
| `_validate_output_wav` | `features/transcription/ffmpeg_utils.py` | 9 | 4.0% | 81 |
| `expire_old_media` | `features/transcription/jobs.py` | 8 | 5.6% | 62 |
| `_post` | `features/transcription/whisper_cloud.py` | 8 | 5.9% | 61 |
| `extract_audio_track` | `features/transcription/ffmpeg_utils.py` | 7 | 3.8% | 51 |
| `recover_interrupted_jobs` | `features/transcription/jobs.py` | 7 | 5.6% | 48 |
| `local_media_entry` | `features/transcription/storage.py` | 7 | 5.6% | 48 |
| `_summarize` | `features/transcription/jobs.py` | 7 | 6.2% | 47 |
| `upsert` | `db/repositories/transcription_repository.py` | 43 | 98.1% | 43 |
| `parse_summary_markdown_or_json` | `features/transcription/summarizer.py` | 34 | 100.0% | 34 |
| `_error_detail` | `features/transcription/whisper_cloud.py` | 6 | 8.3% | 34 |
| `submit_client_transcription` | `features/transcription/service.py` | 29 | 100.0% | 29 |
| `normalize_record` | `features/transcription/segments.py` | 27 | 100.0% | 27 |
| `_recover_open_summaries` | `features/transcription/jobs.py` | 5 | 7.7% | 25 |
| `shutdown` | `features/transcription/jobs.py` | 5 | 11.1% | 23 |
| `filter_hallucinations` | `features/transcription/cleanup.py` | 18 | 100.0% | 18 |
| `progress_events` | `api/transcription_stream.py` | 17 | 100.0% | 17 |
| `find_media_file` | `features/transcription/storage.py` | 12 | 68.8% | 16 |
| `_run` | `features/transcription/jobs.py` | 12 | 69.4% | 16 |
| `condense_transcript_lines` | `features/transcription/summarizer.py` | 16 | 100.0% | 16 |
| `cancel` | `features/transcription/jobs.py` | 4 | 10.0% | 16 |
| `_transcribe` | `features/transcription/pipeline.py` | 15 | 100.0% | 15 |
| `summarize` | `features/transcription/metrics.py` | 15 | 100.0% | 15 |
| `get_available_models_info` | `features/transcription/service.py` | 15 | 100.0% | 15 |
| `_save` | `features/transcription/pipeline.py` | 14 | 94.7% | 14 |
| `save_upload` | `features/transcription/storage.py` | 12 | 76.3% | 14 |
| `job_status` | `features/transcription/service.py` | 13 | 100.0% | 13 |
| `group_turns` | `features/transcription/cleanup.py` | 13 | 100.0% | 13 |
| `pick_local_file` | `api/transcription.py` | 3 | 0.0% | 12 |
| `apply_llm` | `features/transcription/cleanup.py` | 12 | 95.5% | 12 |
| `save_to_knowledge_base` | `features/transcription/service.py` | 12 | 100.0% | 12 |
| `resolve_speech_target` | `features/transcription/whisper_cloud.py` | 11 | 81.2% | 12 |
| `resolve_diarization_target` | `features/transcription/whisper_cloud.py` | 8 | 63.2% | 11 |
| `_sync` | `features/transcription/segments.py` | 11 | 100.0% | 11 |
| `migrate_transcriptions_if_needed` | `core/transcription_migration.py` | 11 | 100.0% | 11 |
| `extract_audio_endpoint` | `api/transcription.py` | 11 | 100.0% | 11 |
| `get_ffmpeg_binary` | `features/transcription/ffmpeg_utils.py` | 9 | 71.4% | 11 |

### Conocimiento y RAG (`knowledge`)

| Función | Archivo | CC | Cobertura | CRAP |
|---|---|---:|---:|---:|
| `migrate_json_to_postgres_if_needed` | `context/knowledge_migration.py` | 19 | 1.8% | 361 |
| `search_chunks_vector` | `context/knowledge.py` | 15 | 3.3% | 218 |
| `search_chunks_trigram` | `context/knowledge.py` | 14 | 3.4% | 190 |
| `_extract_docx` | `context/knowledge.py` | 10 | 4.0% | 98 |
| `search_chunks_fts` | `context/knowledge.py` | 18 | 50.0% | 58 |
| `get_chunks_for_documents` | `context/knowledge.py` | 6 | 6.2% | 36 |
| `assemble_context` | `context/service.py` | 33 | 100.0% | 33 |
| `chunk_text` | `context/knowledge.py` | 5 | 33.3% | 12 |
| `extract_text` | `context/knowledge.py` | 7 | 56.2% | 11 |
| `upload_documents_batch` | `api/knowledge.py` | 11 | 94.7% | 11 |
| `get_db_status` | `context/knowledge.py` | 9 | 73.9% | 10 |

### Chat y capa de IA (`chat-ia`)

| Función | Archivo | CC | Cobertura | CRAP |
|---|---|---:|---:|---:|
| `_handle_completion_error` | `ai/providers/implementations.py` | 38 | 100.0% | 38 |
| `resolve_provider` | `ai/providers/factory.py` | 37 | 100.0% | 37 |
| `sync_frontier_models_catalog` | `ai/frontier_sync.py` | 36 | 97.7% | 36 |
| `update_ai_settings` | `api/routers/ai_settings.py` | 33 | 100.0% | 33 |
| `get_settings_endpoint` | `api/routers/ai_settings.py` | 32 | 100.0% | 32 |
| `get_ai_settings` | `ai/providers/factory.py` | 31 | 100.0% | 31 |
| `complete_stream` | `ai/providers/implementations.py` | 30 | 98.5% | 30 |
| `_prepare_chat` | `ai/runner.py` | 30 | 100.0% | 30 |
| `_prepare_grounded_context` | `ai/runner.py` | 23 | 100.0% | 23 |
| `summarize_logs` | `ai/logging.py` | 22 | 100.0% | 22 |
| `_build_kwargs` | `ai/providers/implementations.py` | 21 | 100.0% | 21 |
| `_validate_tier_models_against_catalog` | `api/routers/ai_settings.py` | 19 | 100.0% | 19 |
| `resolve_model_max_tokens` | `ai/providers/registry.py` | 19 | 100.0% | 19 |
| `_summarize_older` | `ai/history.py` | 17 | 100.0% | 17 |
| `_discover_litellm_models` | `ai/frontier_sync.py` | 17 | 100.0% | 17 |
| `run_agent` | `ai/agent.py` | 16 | 100.0% | 16 |
| `generate_sections_stream` | `ai/section_generator.py` | 15 | 94.0% | 15 |
| `run_agentic_chat_stream` | `ai/runner.py` | 14 | 100.0% | 14 |
| `_format_model_name` | `ai/providers/implementations.py` | 14 | 100.0% | 14 |
| `_complete_once` | `ai/providers/implementations.py` | 14 | 100.0% | 14 |
| `is_artifact_truncated` | `ai/artifacts.py` | 13 | 100.0% | 13 |
| `format_history_as_messages` | `ai/history.py` | 13 | 100.0% | 13 |
| `split_text_into_chunks` | `ai/map_reduce.py` | 12 | 100.0% | 12 |
| `iterate_until_stopped` | `ai/stream_control.py` | 12 | 100.0% | 12 |
| `is_retryable_error` | `ai/providers/implementations.py` | 12 | 100.0% | 12 |
| `_find_litellm_entry` | `ai/frontier_sync.py` | 12 | 100.0% | 12 |
| `extract_artifacts` | `ai/artifacts.py` | 12 | 100.0% | 12 |
| `context_window` | `ai/budget.py` | 12 | 100.0% | 12 |
| `complete_with_continuation` | `ai/runner.py` | 11 | 95.8% | 11 |
| `_search_knowledge` | `ai/tools/registry.py` | 11 | 100.0% | 11 |
| `pick_model` | `ai/catalog.py` | 11 | 100.0% | 11 |
| `_log_chat` | `ai/runner.py` | 11 | 100.0% | 11 |
| `_build_model_description` | `ai/frontier_sync.py` | 11 | 100.0% | 11 |
| `_add_usage` | `ai/section_generator.py` | 11 | 100.0% | 11 |
| `prune_or_summarize_history` | `ai/history.py` | 10 | 93.3% | 10 |
| `map_reduce_condense_context` | `ai/map_reduce.py` | 10 | 100.0% | 10 |
| `list_logs` | `ai/logging.py` | 10 | 100.0% | 10 |
| `__init__` | `ai/providers/implementations.py` | 10 | 100.0% | 10 |
| `apply_cache_breakpoints` | `ai/providers/implementations.py` | 10 | 100.0% | 10 |
| `_accumulate_tool_deltas` | `ai/providers/implementations.py` | 10 | 100.0% | 10 |

### Integraciones y MCP (`integraciones`)

| Función | Archivo | CC | Cobertura | CRAP |
|---|---|---:|---:|---:|
| `validate_mcp_ip_address` | `integrations/executor.py` | 9 | 21.1% | 49 |
| `delete_user_integration` | `core/storage_user_integrations.py` | 7 | 5.3% | 49 |
| `validate_mcp_endpoint_url` | `integrations/executor.py` | 17 | 59.5% | 36 |
| `save_user_integration` | `core/storage_user_integrations.py` | 21 | 81.6% | 24 |
| `update` | `db/repositories/mcp_server_repository.py` | 21 | 100.0% | 21 |
| `load_user_integration` | `core/storage_user_integrations.py` | 12 | 69.0% | 16 |
| `delete_user_integration` | `db/repositories/integration_repository.py` | 4 | 10.0% | 16 |
| `_fetch_integration_payload` | `integrations/sync.py` | 14 | 97.4% | 14 |
| `post` | `integrations/executor.py` | 5 | 30.0% | 14 |
| `execute_tool` | `integrations/executor.py` | 13 | 94.3% | 13 |
| `handle_oauth_callback` | `integrations/jira/integration.py` | 13 | 100.0% | 13 |
| `save_organization_integration` | `db/repositories/integration_repository.py` | 6 | 42.9% | 13 |
| `list_user_credentials` | `db/repositories/integration_repository.py` | 4 | 20.0% | 12 |
| `get_commits` | `integrations/gitlab/integration.py` | 12 | 100.0% | 12 |
| `get_issues` | `integrations/jira/integration.py` | 11 | 100.0% | 11 |
| `destination_host` | `integrations/mcp_policy.py` | 10 | 86.7% | 10 |
| `delete_connection` | `core/storage_integrations.py` | 3 | 7.7% | 10 |
| `normalize_tools` | `integrations/mcp_policy.py` | 10 | 100.0% | 10 |
| `get_merge_requests` | `integrations/gitlab/integration.py` | 10 | 100.0% | 10 |
| `get_jira_oauth_config` | `core/integration_config.py` | 10 | 100.0% | 10 |
| `extract_destinations` | `integrations/mcp_policy.py` | 10 | 100.0% | 10 |
| `execute_mcp_tool` | `integrations/executor.py` | 10 | 100.0% | 10 |

### Generación de documentos Office y plantillas (`documentos`)

| Función | Archivo | CC | Cobertura | CRAP |
|---|---|---:|---:|---:|
| `extract_docx_structure` | `core/template_storage.py` | 45 | 97.8% | 45 |
| `create_inventario_xlsx` | `features/inventario/xlsx_builder.py` | 40 | 100.0% | 40 |
| `get` | `db/repositories/catalog_repository.py` | 6 | 7.1% | 35 |
| `create_levantamiento_docx` | `features/levantamiento/docx_builder.py` | 30 | 99.2% | 30 |
| `create_mejoras_docx` | `features/mejoras/docx_builder.py` | 27 | 99.1% | 27 |
| `create_inventario_docx` | `features/inventario/docx_builder.py` | 26 | 99.1% | 26 |
| `bulk_upsert` | `db/repositories/catalog_repository.py` | 13 | 68.4% | 18 |
| `extract_template_content` | `core/template_storage.py` | 14 | 94.4% | 14 |
| `upsert` | `db/repositories/corporate_template_repository.py` | 13 | 100.0% | 13 |
| `seed_defaults` | `db/repositories/template_repository.py` | 12 | 100.0% | 12 |
| `save_template_update` | `db/repositories/template_repository.py` | 12 | 100.0% | 12 |
| `update_template_metadata` | `core/template_storage.py` | 11 | 100.0% | 11 |

### Agente de documentos y borradores (`document-agent`)

| Función | Archivo | CC | Cobertura | CRAP |
|---|---|---:|---:|---:|
| `handle_agentic_prompt_stream` | `api/document_agent.py` | 51 | 99.2% | 51 |
| `handle_agentic_prompt` | `api/document_agent.py` | 30 | 98.4% | 30 |
| `validate` | `core/document_agent/validator.py` | 29 | 100.0% | 29 |
| `classify_prompt_intent_by_rules` | `api/document_agent.py` | 29 | 100.0% | 29 |
| `resolve_target` | `core/document_agent/validator.py` | 19 | 100.0% | 19 |
| `save_draft_session` | `features/drafts/storage.py` | 16 | 100.0% | 16 |
| `_try_parse_structured_artifact` | `api/document_agent.py` | 13 | 87.5% | 13 |
| `save_draft` | `api/drafts.py` | 13 | 100.0% | 13 |
| `_prepare_chat_run` | `api/document_agent.py` | 13 | 100.0% | 13 |
| `_load_active_template_info` | `api/document_agent.py` | 13 | 100.0% | 13 |
| `_finalize_answer` | `api/document_agent.py` | 12 | 100.0% | 12 |
| `_scan_drafts_from_disk` | `features/drafts/storage.py` | 10 | 95.5% | 10 |
| `_evaluate_artifacts_rubric` | `api/document_agent.py` | 10 | 100.0% | 10 |

