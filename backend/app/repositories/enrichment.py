"""Atomic metadata and provenance publication inside the T06 guarded transaction."""

from psycopg.types.json import Jsonb

from app.dto import Enrichment
from app.enrichment import EnrichmentResult


class EnrichmentRepository:
    @staticmethod
    def publish(conn, job, result: EnrichmentResult):
        fields = Enrichment.model_validate(result.fields.model_dump(), strict=True)
        conn.execute(
            """UPDATE notes SET summary=%s, tags=%s, category=%s, entities=%s,
               updated_at=clock_timestamp() WHERE id=%s""",
            (
                fields.summary,
                Jsonb(fields.tags),
                fields.category,
                Jsonb(fields.entities),
                job.note_id,
            ),
        )
        if fields.title:
            conn.execute(
                """UPDATE notes SET title=%s WHERE id=%s AND NOT title_is_explicit
                   AND title = (SELECT a.original_name FROM sources s
                                JOIN attachments a ON a.source_id = s.id
                                WHERE s.note_id = notes.id LIMIT 1)""",
                (fields.title, job.note_id),
            )
        conn.execute(
            """INSERT INTO enrichments(note_id,job_id,model,prompt_version)
               VALUES (%s,%s,%s,%s) ON CONFLICT (note_id) DO UPDATE
               SET job_id=EXCLUDED.job_id, model=EXCLUDED.model,
                   prompt_version=EXCLUDED.prompt_version, created_at=clock_timestamp()""",
            (job.note_id, job.id, result.model, result.prompt_version),
        )
