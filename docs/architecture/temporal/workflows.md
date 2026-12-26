# Temporal Workflows

## Основные Workflows

| Workflow                 | Триггер                     | Ответственность                            |
|--------------------------|-----------------------------|--------------------------------------------|
| `AssetIngestionWorkflow` | `UploadCompletionRequested` | Принятие, проверка и публикация файла      |
| `AssetDeletionWorkflow`  | `AssetDeletionRequested`    | Физическое удаление                        |
| `ExpireUploadsWorkflow`  | Temporal Schedule           | Обработка истёкших UploadSession           |
| `ReconciliationWorkflow` | Temporal Schedule           | Восстановление консистентности после сбоев |
| `FrameExtractionWorkflow` | `ProcessingJobCreated`     | Извлечение кадров видео и публикация assets |

## Asset Ingestion Pipeline

```mermaid
flowchart TD
    %% Шаги
    Step1["<b>01 Finalize upload</b><br/>Завершение multipart, проверка размера, фиксация BlobRef<br/><i>media.storage</i>"]
    
    Step2["<b>02 Inspect and accept</b><br/>Определение MIME, сохранение FileMeta и переход в QUARANTINED<br/><i>media.core</i>"]
    
    Step3["<b>03 Scan asset</b><br/>ClamAV · streaming · security verdict<br/><i>media.security</i>"]
    
    Step4["<b>Apply security report</b><br/>Атомарное сохранение результата и доменного перехода"]

    %% Связи
    Step1 --> Step2
    Step2 --> Step3
    Step3 --> Step4

    %% Результаты
    Step4 --> Clean["<b>CLEAN</b><br/>READY<br/>AssetReady"]
    Step4 --> Blocked["<b>BLOCKED</b><br/>REJECTED<br/>AssetRejected"]
    Step4 --> Error["<b>ERROR</b><br/>Retry<br/>Нет публикации"]

    %% Стилизация
    classDef step fill:#1e1e1e,stroke:#333,stroke-width:1px,color:#fff,text-align:left;
    classDef clean fill:#0f2417,stroke:#28a745,stroke-width:2px,color:#fff,text-align:left;
    classDef blocked fill:#2a1215,stroke:#dc3545,stroke-width:2px,color:#fff,text-align:left;
    classDef error fill:#2b2210,stroke:#ffc107,stroke-width:2px,color:#fff,text-align:left;

    class Step1,Step2,Step3,Step4 step;
    class Clean clean;
    class Blocked blocked;
    class Error error;
```

**Примечание**: Инфраструктурная ошибка не является отрицательным или положительным результатом антивирусной проверки.

`apply_security_report` - атомарно сохраняет результат проверки и выполняет доменный переход.
