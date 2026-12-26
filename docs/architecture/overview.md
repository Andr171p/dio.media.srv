# Обзор архитектуры

## Текущая архитектура

```mermaid
flowchart TB
    subgraph CommunicationsService["Communications Service"]
        direction TB
        MA["Meeting Agent"]
        AFP["Audio & File Processing"]
        STT["Speech-to-Text / Diarization"]
        CM["Communication Management"]
        AIA["AI Analysis"]
    end

    %% Стилизация для соответствия картинке
    classDef default fill:#2d2b29,stroke:#524e48,stroke-width:2px,color:#fff,rx:8,ry:8;
    classDef outer fill:#1c1b1a,stroke:#d98b2b,stroke-width:2px,color:#fff,rx:12,ry:12;
    
    class MA,AFP,STT,CM,AIA default;
    class CommunicationsService outer;
```

Технические возможности привязаны к одному продуктовому домену. Другие продукты вынуждены зависеть от Communications или повторять его реализацию.

## Предлагаемая архитектура

```mermaid
flowchart TB
    %% Продукты
    subgraph Products["Продукты"]
        direction LR
        MA["Meeting<br>Agent"]
        MSG["Messenger"]
        AI["AI Chats"]
        KB["Knowledge<br>Base"]
    end

    %% Подсистема медиа
    subgraph Subsystem["DIOS Media Subsystem"]
        direction LR
        AM["Asset Management"]
        STT["Speech-to-Text"]
        
        MP["Media Processing"]
        CS["Content Security"]
        
        CE["Content Extraction"]
        MD["Media Delivery / CDN"]
    end

    %% Хранилище
    S3["Object Storage / S3"]

    %% Связи
    MA --> Subsystem
    MSG --> Subsystem
    AI --> Subsystem
    KB --> Subsystem

    Subsystem --> S3

    %% Стилизация (опционально, для соответствия тёмной теме)
    classDef default fill:#1e2332,stroke:#3b4b66,stroke-width:2px,color:#fff;
    classDef subsystem fill:#1a243b,stroke:#5a7bbd,stroke-width:2px,color:#fff;
    classDef storage fill:#2a2e3d,stroke:#4a5568,stroke-width:2px,color:#fff;
    
    class MA,MSG,AI,KB default;
    class AM,STT,MP,CS,CE,MD subsystem;
    class S3 storage;
```

Продукты используют общие возможности обработки медиа, не зная об устройстве друг друга.

## Переход от продуктовых сервисов к платформенным возможностям

Сейчас Communications объединяет несколько совершенно разных зон ответственности:
 - Подключение к встречам и запись разговоров.
 - Хранение и обработку аудио.
 - Транскрибацию и разделение речи по спикерам.
 - Представление коммуникаций.
 - AI-анализ, формирование протоколов, выводов и задач.

При этом только часть из них действительно относится к домену коммуникаций.

Также сервисы других продуктов начинают зависеть от Media модуля DIO Desk, что сильно увеличивает связанность
и заставляет сервисы реализовывать свои надстройки над общей логикой.

## Декомпозиция Media Service

Выделим 6 основных функциональных модулей:

### Asset Management

Ядро подсистемы. Управление объектами, метаданными, upload sessions, multipart upload, storage providers, lifecycle и удалением файлов.

Основные сущности: `Asset`, `UploadSession`, `AssetVariant`.

Публичные lifecycle-факты (`media.asset.*`, `media.processing.job.*`) пишутся в transactional outbox и публикуются outbox relay в topic exchange `dios.events`. Интегрирующиеся сервисы подписываются на эти события; HTTP GET остаётся fallback. Progress (`media.processing.job.progressed`) публикуется воркерами best-effort и в outbox не хранится.

## Speech Processing

Распознавание речи, определение языка, диаризация, нормализация аудио, временные метки, генерация субтитров.

`Whisper`, `faster-whisper`, `внешние STT-провайдеры`.

## Media Processing

Конвертация видео и аудио, сжатие изображений, thumbnails, waveform для голосовых сообщений, извлечение аудиодорожек и технических метаданных.

`FFmpeg`, `FFprobe`, `Pillow`, `libvips`.

## Content Security

Антивирусное сканирование, определение реального типа файлов, карантин, проверка архивов, обнаружение потенциально опасного содержимого.

`ClamAV`, `специализированные security providers`.

## Content Extraction

OCR, извлечение текста из PDF и офисных документов, распознавание структуры документов, таблиц и визуального содержимого.

Переиспользуется в `Knowledge Base`, `AI Chats`, `DIO Desk`.

## Media Delivery

Абстракция доставки контента: presigned S3 URLs, CDN signed URLs, публичные ссылки, выбор подходящего варианта изображения или видео.

Прозрачная для потребителей работа с различными `CDN` и `storage providers`.
