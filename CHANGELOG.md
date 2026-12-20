# Changelog / 변경 기록

## 0.0.20

### 한국어

- Codex 등 외부 프로그램이 시간 초과로 정리되는 순간 마침 끝나면, macOS가 내는 오류 때문에 시간 초과가 ‘실행할 수 없음’으로 잘못 기록되던 문제를 고쳤습니다. 이제 정상적으로 시간 초과로 처리되고 다시 시도합니다.
- Codex의 코드 실행 호스트, 하위 에이전트, 브라우저 등을 끕니다. 0.179.0에서 `exec` 시도는 명령과 경고가 모두 실행 차단을 확인하고 한 번만 시도했을 때 통과합니다. 다른 도구 호출이나 알 수 없는 동작이 섞이면 요약을 중단합니다.
- 0.163–0.167과 0.170을 포함한 모든 Codex 버전은 새 미끼 파일 시험을 통과해야 다시 ‘확인됨’으로 표시됩니다. 모델·속도·추론 강도를 바꾸면 새 설정으로 통과한 기록이 있는지 확인하고 없으면 다시 시험합니다. 시험에는 회의 내용을 보내지 않습니다.

### English

- When an external program such as Codex happened to exit just as a timeout was cleaning it up, macOS returned an error that turned the timeout into "cannot execute". It is now recorded as a timeout and retried.
- Codex now runs with the Code Mode host, subagents, browser access and other tools disabled. In 0.179.0, a single blocked `exec` attempt is accepted only when both the command and the CLI warning confirm the host is disabled. Any other tool call or unknown activity stops the summary.
- All Codex versions, including 0.163–0.167 and 0.170, must pass the new decoy file check to be marked verified again. Changing the model, speed or reasoning effort triggers a new check unless that configuration has already passed. The check sends no meeting content.

## 0.0.19

### 한국어

- Codex 교정·분류·요약에 기본으로 GPT-6.2 Sol을 지정합니다. 고급 설정의 ‘Codex 모델’에서 바꿀 수 있습니다. 모델을 바꾼 뒤 이어서 처리하면 기존 받아쓰기와 화자 분리를 재사용하고 교정부터 다시 합니다.
- Cohere Nano와 Cohere 2의 첫 받아쓰기에서 조용한 지점을 골라 녹음을 나누고 후보 4개를 비교합니다. 2026-12-20에 한국어 회의 4개를 Cohere 2 8비트(mlx-audio 0.6.10)로 비교한 결과, 클로바/삼성 전사본 대비 평균 글자 오류율은 12.21/16.54%에서 11.66/16.16%로 낮아졌습니다. 두 전사본은 사람이 만든 정답이 아닙니다.
- 설정 → 고급 → ‘Cohere 빔 크기’(`asr.beam_size`, 정수 1~8)에서 후보 수를 바꿀 수 있습니다. 1은 이전처럼 매번 가장 유력한 후보만 고릅니다. 여러 후보를 비교할 수 없으면 한 후보로 계속하고 회의록에 확인을 요청합니다. 완료한 녹음은 자동으로 다시 처리하지 않으며 ‘요약만 다시’는 기존 받아쓰기를 유지합니다.

### English

- Codex correction, classification, and summaries now use GPT-6.2 Sol by default. To choose another model, go to Settings → Advanced → Codex model. Resuming after a model change keeps the existing transcription and speaker separation and starts again at correction.
- Cohere Nano and Cohere 2 now split recordings at quiet points and compare four candidates on the first pass. On 2026-12-20, mean character error against CLOVA/Samsung transcripts fell from 12.21/16.54% to 11.66/16.16% over four Korean meetings with Cohere 2 8-bit (mlx-audio 0.6.10). Neither reference is human ground truth.
- Change the candidate count in Settings → Advanced → Cohere beam size (`asr.beam_size`, integer 1–8). Set 1 for the previous greedy decoding. If beam search is unavailable, transcription continues with one candidate and the note flags it for review. Finished recordings are not rerun automatically. “Re-summarize only” keeps the existing transcript.

## 0.0.18

### 한국어

- 받아쓰기 모델에 **Cohere Transcribe 2**(`asr.model = "cohere-2"`)를 고를 수 있습니다. 근거(2026-12-18, MacBook M3 Max, 실제 한국어 회의 4개 2시간 25분, 엔진의 받아쓰기 경로 그대로): 클로바 전사본 대비 글자 오류율 Nano 14.2% → Cohere 2 12.2%, 삼성 대비 17.1% → 16.5%이고 4개 회의 모두 Cohere 2가 낮았습니다. 처리 시간은 약 2배, 메모리는 약 5GB입니다. 예전 시험에서 Cohere 2가 같은 단어를 509번 반복하던 구간은 반복 감지·15초 조각 재시도로 사라졌습니다(최대 5번 연속).
- '정확하게'는 Cohere Transcribe 2(2.6GB)로 첫 받아쓰기를 합니다. Nano 기본값은 그대로이며, '빠르게'와 '균형'에서도 Nano를 씁니다. 세 프리셋 모두 2차 받아쓰기를 끕니다.
- 고급 설정에서 첫 받아쓰기와 2차 받아쓰기에 Cohere 2를 동시에 고르면 저장하지 않습니다. 첫 모델을 바꿔도 화자 분리·언어 감지 결과는 재사용합니다.
- 필요한 고정 버전의 모델 파일을 일부만 받았다면 설치 점검과 설정에서 없는 모델로 표시합니다. 받기를 누르면 빠진 파일을 채웁니다.

### English

- **Cohere Transcribe 2** can be chosen as the transcription model (`asr.model = "cohere-2"`). Evidence (2026-12-18, MacBook M3 Max, four real Korean meetings, 2 h 25 min, through the engine's own path): character error rate against the CLOVA transcripts 14.2% with Nano vs 12.2% with Cohere 2, against Samsung 17.1% vs 16.5%, lower on all four meetings; about twice the time and about 5 GB of memory. The stretch where an earlier test repeated one word 509 times is gone with the loop check and 15-second retry (at most 5 in a row).
- Accurate uses Cohere Transcribe 2 (2.6 GB) for the first transcription. Nano remains the default and is still used by Fast and Balanced. All three presets turn off the second pass.
- Advanced settings won't save Cohere 2 for both passes. Switching the first model keeps the speaker separation and language detection results.
- Setup and installation checks mark partial snapshots as missing. Downloading fills in the missing files for the pinned model version.

## 0.0.17

### 한국어

- 설정 마법사가 여섯 단계에서 네 단계(시작 · 요약 엔진 · 폰 연결 · 시험 녹음)가 됐습니다. '시작'에서 이 Mac 점검은 통과하면 한 줄로 접히고, 회의록 폴더를 고르며, 지금 설정에 필요한 모델이 없으면 뒤에서 받기 시작합니다(기다리지 않고 다음으로 갈 수 있음). 예전 주소 `/setup/5`·`/setup/6`은 새 3·4단계로 넘어갑니다.
- 요약 엔진 연결은 카드 하나입니다. 로그인된 엔진을 하나 추천하고, 동의 체크(대화록·파일 이름·프로젝트 목록을 그 엔진에 보냄, 음성은 보내지 않음)와 '연결하고 확인' 버튼 한 번으로 저장·시험 호출까지 합니다. 로그인이 필요하면 'Codex 로그인 열기'가 이 Mac의 터미널에서 `codex login`(Claude는 `claude`)을 엽니다. 엔진별 상태·순서·보낼 항목·로컬 전용은 '고급'에 그대로 있습니다. 같은 카드가 설정과 (쓸 수 있는 엔진이 없을 때) 홈에도 나옵니다.
- 폰 연결은 지금 할 단계만 크게 보이고, 끝난 단계는 한 줄로 접히며, Mac이 폴더를 받으면 다음 단계가 저절로 열립니다.
- 설정이 '기본'과 '고급' 탭으로 나뉩니다. 기본은 회의록 폴더, 언어, 요약 엔진, 빠르기와 정확도, 폰, 업데이트입니다. 고급은 이전 설정 화면 그대로입니다.
- 새 '빠르기와 정확도'는 세 설정을 한 번에 바꿉니다. 빠르게 = 2차 받아쓰기 끔 + Codex 빠르게(구독 사용량 약 2.5배), 균형(기본) = 2차 끔 + Codex 보통, 정확하게 = Cohere 2 2차 받아쓰기(모델 2.6GB 추가) + Codex 보통. 세 경우 모두 교정 조각 3개 동시. 직접 바꾼 값은 '직접 설정'으로 표시됩니다.
- 새 API: `POST /api/providers/{name}/login`(Codex·Claude만, 정해진 명령만 실행), `GET /api/setup/models`, `POST /api/setup/models/download`(한 번에 하나, 처리 중인 녹음 뒤에 차례로, 작업 여유 2GB 확인).

### English

- The setup wizard goes from six steps to four (start, summary engine, phone, test recording). On start the Mac check folds to one line when it passes, you pick the notes folder, and any model the current settings need but this Mac lacks starts downloading in the background (you can move on meanwhile). Old addresses `/setup/5` and `/setup/6` redirect to the new steps 3 and 4.
- Connecting a summary engine is one card: it recommends one signed-in engine, and one consent box (the transcript, file name and project list go to that engine, audio never does) plus one "Connect and check" button save and run the test call. If sign-in is needed, "Open Codex sign-in" opens `codex login` (`claude` for Claude) in Terminal on this Mac. Per-engine status, order, fields and local-only stay under Advanced. The same card appears in Settings and on Home when no engine is usable.
- The phone step shows only the current step large, folds finished ones to a line, and opens the next step by itself once the Mac receives the folder.
- Settings has Basic and Advanced tabs. Basic: notes folder, language, summary engine, speed and accuracy, phone, updates. Advanced is the previous Settings screen unchanged.
- New Speed and accuracy sets three settings at once: Fast = second pass off + Codex fast (about 2.5x subscription usage), Balanced (default) = second pass off + Codex standard, Accurate = Cohere 2 second pass (2.6 GB more models) + Codex standard; all send 3 correction chunks at once. Values changed by hand show as Custom.
- New API: `POST /api/providers/{name}/login` (Codex and Claude only, fixed commands), `GET /api/setup/models`, `POST /api/setup/models/download` (one at a time, queued behind recordings being processed, 2 GB working space checked).

## 0.0.16

### 한국어

- **2차 받아쓰기는 이제 기본이 꺼짐입니다.** 새 설정 `second_pass.model`(설정 화면 '받아쓰기 모델' 구역의 '2차 받아쓰기')은 `off`(끔, 기본)·`cohere-2`(Cohere Transcribe 2, 정확도 우선)·`whisper`(이전 방식) 중에서 고릅니다. 끄면 2차 단계는 모델을 부르지 않고 빈 결과를 남기며(단계 기록은 `not_run`), 교정은 참고 전사 없이 돕니다. **`settings.toml`에 `second_pass.model`이 없는 기존 설치는 업데이트 뒤 기본값 `off`가 되므로, 지금까지 항상 돌던 2차 받아쓰기(Whisper)가 꺼집니다.** 켜려면 설정에서 고르세요. 이미 끝난 회의록은 자동으로 다시 하지 않고, 값을 바꾸면 그 뒤 처리하는 녹음과 '처음부터 다시'부터 적용됩니다. 끔 ↔ 켬을 바꾸면 2차 받아쓰기와 그 뒤 단계(교정·분류·요약)만 다시 하고 화자 분리·언어 감지·1차 받아쓰기는 다시 쓰입니다.
- 기본이 끔인 이유: 1차 받아쓰기 모델이 Nano로 바뀌어 더 정확해진 뒤로 2차를 붙여도 얻는 이득이 글자 오류율 1점 이내이고, 끄면 회의마다 시간(Cohere 2 약 2분, Whisper는 그 몇 배)과 모델 2.6GB를 아낍니다.
- 켜면 얻는 것: Codex 교정 시험에서 Cohere 2를 참고로 붙이면 5분 클립 2개 × 전사본 2개 4쌍 모두 참고 없는 교정보다 글자 오류율이 낮았습니다(−0.1~−1.0점. Whisper는 2쌍). 1차(Nano)와 다르게 받아 적은 곳이 실제 오류인 비율도 Cohere 2가 0.70 / 0.68(클로바 / 삼성), Whisper가 0.39 / 0.41이고 처리 시간은 Whisper의 약 1/4입니다(2026-12-09 조사, MacBook M3 Max, 한국어 전체 회의 4개, 삼성·클로바 전사본 대비이며 정답이 아님). **한계: 교정 시험은 5분 클립 2개에 Codex 호출이 조건당 1회뿐이고 삼성·클로바 전사본 대비라 방향성 근거일 뿐입니다.** 용어·고유명사 교정은 이 지표로 보지 못했습니다.
- Cohere 2 2차 받아쓰기는 단어 시각 없이 30초 조각 하나를 한 행으로 남깁니다(교정이 시간창 단위로만 읽고, 단어 정렬이 반복 루프에서 내는 오류 경로를 피합니다). 교정에 넘길 때는 행의 절반 이상이 창 안에 있을 때만 그 창의 참고 글에 넣어, 30초 행이 창 끝에서 통째로 끌려오거나 빠지지 않게 했습니다(이 규칙은 Whisper 단어 행에도 적용되며 경계의 단어 하나 차이만 납니다). 반복 루프는 15초 조각으로 한 번 다시 받아쓰고, 그래도 남으면 `dropped`로 옮깁니다. Cohere는 단어 목록을 받지 못해 Cohere 2를 고르면 단어 목록은 교정에만 쓰입니다(Whisper 선택은 2차에도 씁니다). 언어 감지는 어느 쪽이든 Whisper를 쓰므로 Whisper 모델은 늘 받습니다.
- 내려받을 모델: 기본(2차 끔)은 3개 약 2.4GB(실측 2.38GB)로 0.0.14·0.0.15와 같습니다. `cohere-2`를 고를 때만 Cohere 2(2.57GB)가 더해져 약 5.0GB(실측 4.95GB)입니다. 1차를 Qwen3로 바꾸면 약 5.6GB, Qwen3와 Cohere 2를 함께 쓰면 약 8.1GB입니다. `python -m quietclerk.models prefetch [--second-pass off|cohere-2|whisper]`와 설치 마법사·앱 설치 문구의 크기와 디스크 기준(4.5GiB)이 이에 맞습니다. 앱 업데이트는 이 버전이 필요로 하는데 이 Mac에 없는 모델만 받으므로, 2차를 끈 설치는 Cohere 2를 받지 않습니다.
- 실측(MacBook, 워커 경로로 Cohere 2 2차 받아쓰기만): 5분 클립 9.9초·최대 2.78GB, 42분 전체 회의 32.4초·3.05GB, 둘 다 `dropped` 0.

### English

- **The second pass is now off by default.** The new setting `second_pass.model` (Settings → Transcription model section → Second pass) is `off` (default), `cohere-2` (Cohere Transcribe 2, accuracy first) or `whisper` (the earlier way). When it is off the second-pass stage loads no model and writes an empty reading (the stage is recorded as `not_run`), and the correction runs without a reference transcription. **An existing installation whose `settings.toml` has no `second_pass.model` gets the default `off` after the update, so the second pass that always ran until now (Whisper) is turned off.** To turn it on, choose it in Settings. Finished minutes are not redone automatically; the choice applies to recordings processed afterwards and to "Redo from scratch". Switching between off and a model redoes the second pass and what follows (correction, classification, summary) and reuses diarization, language detection and the first transcription.
- Why it is off: with Nano as the first pass the second pass gains within 1 point of character error, and leaving it off saves time (about 2 minutes with Cohere 2, several times more with Whisper) and 2.6 GB for every meeting.
- What turning it on gets you: in the Codex correction test, attaching Cohere 2 as the reference gave a lower character error than the correction without a reference in all 4 of 4 pairs (two 5-minute clips × two transcripts; −0.1 to −1.0 points; Whisper in 2 of 4). Where the second reading differs from the first (Nano) it was a real error 0.70 / 0.68 of the time for Cohere 2 (CLOVA / Samsung) and 0.39 / 0.41 for Whisper, in about a quarter of Whisper's time (2026-12-09 research, MacBook M3 Max, four full Korean meetings, measured against the Samsung and CLOVA transcripts, which are not ground truth). **Limits: the correction test used two 5-minute clips and one Codex call per condition, measured against the Samsung and CLOVA transcripts: a direction, not a proof.** Term and proper-noun correction is not visible in this metric.
- The Cohere 2 second pass keeps one row per 30-second chunk instead of word times (the correction reads it only by time window, and the aligner's repetition error path is avoided). When handing text to the correction, a row counts for a window only when at least half of it lies inside, so a 30-second row is neither dragged in whole at the window's end nor lost (the rule also applies to Whisper's word rows and changes only the word at a window edge). A repetition loop is decoded once more in 15-second pieces and moved to `dropped` if it remains. Cohere cannot take a word list: with Cohere 2 the word list reaches only the correction (the Whisper choice still uses it in the second pass). Language detection uses Whisper either way, so the Whisper model is always downloaded.
- What is downloaded: three models, about 2.4 GB by default with the second pass off (2.38 GB measured), the same as 0.0.14 and 0.0.15. Cohere 2 (2.57 GB) is added only when you choose `cohere-2`: about 5.0 GB (4.95 GB measured). About 5.6 GB with Qwen3 as the first model, about 8.1 GB with Qwen3 and Cohere 2. `python -m quietclerk.models prefetch [--second-pass off|cohere-2|whisper]`, the sizes and the disk requirement (4.5 GiB) in the setup wizard and the app installer texts match. An app update downloads only a model this version needs and this Mac lacks, so an installation with the second pass off never downloads Cohere 2.
- Measured (MacBook, the Cohere 2 second pass only, through the worker path): a 5-minute clip in 9.9 s and at most 2.78 GB, a 42-minute full meeting in 32.4 s and 3.05 GB, both with `dropped` 0.

## 0.0.15

### 한국어

- 교정 단계가 60턴 조각을 동시에 여러 개 Codex(및 다른 CLI 엔진)에 보냅니다. 새 설정 `providers.parallel`(설정 화면의 '동시에 보내는 조각 수', 1~4, 기본 3)이 한 번에 몇 조각을 보낼지 정하고, 1이면 이전처럼 하나씩 보냅니다. 조각은 서로 독립이고 결과를 조각 순서로 합치므로 같은 응답이면 `corrected.json`은 순차 실행과 바이트까지 같습니다. 이 값은 결과에 영향이 없어 캐시 키에 넣지 않았고, 바꿔도 끝난 교정을 다시 하지 않습니다. 로그인 만료·도구 사용 감지 같은 치명적 오류가 한 조각에서 나면 아직 시작하지 않은 조각은 보내지 않습니다. 분류·요약은 호출이 하나라 그대로입니다.
- 근거(2026-12-09, 이 개발 Mac, 합성 문장 2조각 120턴, Codex 한 번씩 측정): 교정 시간이 `providers.parallel = 1`에서 109.4초, `2`에서 56.0초입니다. Mac mini 실측은 이 버전을 배포한 뒤 확인합니다.
- 내부: 엔진 실행 칸이 파이프라인 호출은 함께, 제공자 점검·도구 차단 시험은 단독으로 쓰도록 바뀌었습니다. 작업 스레드는 DB 연결을 따로 열어 쓰고 호출 번호·조각 지도는 잠금으로 지킵니다.

### English

- The correction stage now sends several 60-turn chunks to Codex (and the other CLI engines) at once. The new setting `providers.parallel` (Settings → Pieces sent at once, 1–4, default 3) sets how many go out together; 1 sends them one after another as before. Chunks are independent and the results are joined in chunk order, so with the same replies `corrected.json` is byte-identical to a sequential run. The value cannot change the result, so it is not part of the cache key: changing it never redoes a finished correction. If one chunk hits a fatal error (sign-in expired, tool use detected), chunks that have not started are not sent. Classification and summarising are one call each and stay as they were.
- Evidence (2026-12-09, this development Mac, synthetic text, 2 chunks of 60 turns, one Codex run each): correction took 109.4 s with `providers.parallel = 1` and 56.0 s with `2`. The Mac mini measurement follows once this version is deployed.
- Internal: the engine slot is shared by pipeline calls and held alone by provider checks and tool-block tests. Worker threads open their own database connection; the call numbers and chunk map are guarded by a lock.

## 0.0.14

### 한국어

- 받아쓰기 모델을 고를 수 있습니다. 새 설정 `asr.model`(설정 화면의 '받아쓰기 모델')의 기본값은 **Cohere Transcribe 2 Nano**이고, 이전 방식인 Qwen3-ASR + aligner(`qwen3`)도 고를 수 있습니다. 이미 끝난 녹음은 자동으로 다시 하지 않고, 바꾼 뒤 처리하는 녹음과 '처음부터 다시'부터 새 모델을 씁니다. 모델이 바뀌면 받아쓰기와 그 뒤 단계만 다시 하고, 화자 분리·언어 감지·2차 받아쓰기는 다시 쓰입니다.
- 근거(2026-12-09, MacBook M3 Max, 같은 한국어 전체 회의 4개 2시간 25분, 단어 목록 없이): 삼성·클로바 전사본 대비 글자 오류율(회의 4개 평균, 클로바 / 삼성)은 Nano 13.7 / 17.0%, Qwen3 17.0 / 19.3%이고 처리 시간은 80초 대 383초입니다. 전사본은 정답이 아닙니다. Mac mini 56분 회의 실측은 39초, 메모리 3.4GB. Nano는 반복 루프가 1회(6단어) 있었습니다. Qwen3는 0회입니다.
- Cohere는 단어 목록을 받지 못합니다. Nano를 쓰면 단어 목록은 2차 받아쓰기와 교정에만 쓰입니다(`qwen3`는 받아쓰기에도 씁니다).
- 반복이 나온 조각은 15초 이하로 나눠 한 번 다시 받아쓰고, 그래도 반복이면 반복 구간을 `dropped`로 옮깁니다. 단어 시각 계산 오류(`Not enough audio frames for the transcript's CTC labels`)가 나면 그 조각을 더 작게 나눠 다시 받아쓰고, 그래도 시각을 못 구하면 텍스트를 버리지 않고 세그먼트 길이의 행 하나로 남깁니다. 로그에는 작업 ID와 이유 코드만 남깁니다.
- 내려받을 모델이 선택에 따라 달라집니다. 기본은 3개 약 2.4GB(Nano 0.57GB), Qwen3는 4개 약 5.6GB(ASR+aligner 3.74GB)입니다. `python -m quietclerk.models prefetch [--asr cohere-nano|qwen3]`와 설치 마법사·앱 설치 문구가 이에 맞습니다. 앱 업데이트는 이 버전이 필요로 하는데 이 Mac에 없는 모델만 받습니다.
- `mlx-audio`를 0.6.4에서 0.6.10으로 올렸습니다(Cohere 포트가 필요).

### English

- The transcription model is a choice. The new setting `asr.model` (Settings → Transcription model) defaults to **Cohere Transcribe 2 Nano**; the earlier Qwen3-ASR + aligner is `qwen3`. Finished recordings are not redone automatically; recordings processed after the change and "Redo from scratch" use the new model. A change redoes transcription and what follows it; diarization, language detection and the second pass are reused.
- Evidence (2026-12-09, MacBook M3 Max, the same four full Korean meetings, 2 h 25 min, no word list): character error against the Samsung and CLOVA transcripts (averages over the four meetings, CLOVA / Samsung) is 13.7 / 17.0 % for Nano and 17.0 / 19.3 % for Qwen3, in 80 s against 383 s. The transcripts are not ground truth. On the Mac mini, a 56-minute meeting took 39 s and 3.4 GB. Nano had one repetition loop (6 words); Qwen3 had none.
- Cohere cannot take a word list. With Nano the word list reaches only the second pass and the correction (`qwen3` also uses it while transcribing).
- A chunk with a repetition loop is decoded once more in pieces of 15 s or less; if the repetition remains, it is moved to `dropped`. When word timing fails (`Not enough audio frames for the transcript's CTC labels`) the chunk is decoded again in smaller pieces, and if timing still fails the text is kept as one row spanning its segment instead of being lost. Logs carry only the job ID and a reason code.
- What is downloaded follows the choice: three models, about 2.4 GB by default (Nano 0.57 GB), four models, about 5.6 GB with Qwen3 (ASR + aligner 3.74 GB). `python -m quietclerk.models prefetch [--asr cohere-nano|qwen3]`, the setup wizard and the app installer texts match. An app update downloads only a model this version needs and this Mac lacks.
- `mlx-audio` goes from 0.6.4 to 0.6.10 (the Cohere port needs it).

## 0.0.13

### 한국어

- Codex 새 버전을 엔진이 스스로 확인합니다. 시작할 때와 10분마다 버전·실행 파일을 보고, 처음 보는 버전이면 미끼 파일 시험을 돌립니다. 통과하면 대기 중인 녹음을 이어서 처리하고 설정 화면에 "자동 확인됨"을 표시합니다. 이 시험은 증명이 아니라 회귀 검사입니다. 실제 요약 호출도 같은 엄격한 이벤트 검사를 거쳐, 도구·MCP 호출이나 모르는 동작이 나오면 막고 녹음은 대기합니다. 확인 기록은 버전 전체·실행 파일 경로·해시에 묶이고, 호출 직전에 해시를 다시 확인합니다. 레이트 리밋·시간 초과 같은 일시 실패는 30분·2시간·6시간 간격으로 다시 시험합니다.
- 같은 이유로 12시간 넘게 멈춘 녹음을 세어 운영 알림으로 보내고, 홈 화면 '확인해 주세요'에 몇 시간째인지 표시합니다. 일시정지로 기다리는 녹음은 세지 않습니다.
- 로그와 운영 기록에 녹음 파일 이름 대신 작업 ID를 남깁니다.
- 받는 폴더를 여러 개 읽습니다. 설정 `extra_inboxes`(설정 화면의 ‘추가 받는 폴더’, 최대 8개)에 폴더를 더하면 기존 받는 폴더와 같은 규칙(안정 대기, 격리 복사, 같은 내용은 작업 하나, 기준 시각·포함 목록)으로 읽습니다. 갤럭시 통역 앱의 `Recordings/Interpreter`를 두 번째 Syncthing 폴더로 받아 처리하는 용도입니다(통화 녹음은 계속 보내지 않습니다). 아직 없는 폴더는 건너뛰고 상태에 표시합니다. 기존 녹음 화면은 어느 폴더의 파일인지 보이고, 폴더별로 요청합니다. 처음 열 때 DB의 `files` 표가 폴더별 구분으로 바뀌며 기존 행은 기존 받는 폴더 것으로 남습니다.
- Codex 새 버전 자동 확인: 시험이 오직 MCP 목록 조회 하나 때문에 실패하면(MCP 서버가 없는 0.170에서 새 프롬프트 12번 중 1번 실측) 같은 버전·파일로 바로 한 번만 다시 시험합니다. 두 번째에도 MCP면 지금처럼 영구 실패이고, 카나리·명령·파일·웹 등 다른 보안 실패는 다시 시험하지 않습니다. 실제 요약 호출의 MCP 거부는 그대로입니다.

### English

- The engine verifies new Codex versions itself. At start and every 10 minutes it checks the version and executable; a version it has not seen gets the decoy-file test. A pass resumes waiting recordings and shows "verified automatically" in Settings. The test is a regression check, not a proof: real summary calls go through the same strict event check, and any tool or MCP call or unknown event blocks the call and the recording waits. A verification is bound to the full version, executable path and hash, re-hashed right before each call. Transient failures (rate limit, timeout) are retried after 30 minutes, 2 hours and 6 hours.
- Recordings stuck for more than 12 hours for the same reason are counted for the operator alert and shown with their age under "Needs a look" on Home. Recordings waiting only because processing is paused are not counted.
- Logs and ops records carry the job ID instead of the recording file name.
- Several receiving folders. Add folders to the `extra_inboxes` setting (Settings → Extra inboxes, up to 8) and they are read by the same rules as the inbox (settle time, quarantine copy, one job per content, cutoff and include list). Meant for the Galaxy interpreter app's `Recordings/Interpreter` as a second Syncthing folder (call recordings are still not sent). A folder that does not exist yet is skipped and shown in the status. The Older recordings screen shows which folder a file is in and requests per folder. On first start the database `files` table becomes per folder; existing rows stay with the primary inbox.
- Automatic Codex check: when the test fails only because of an MCP listing call (seen in 1 of 12 runs with the new prompt on 0.170, which has no MCP server), it is run once more at once for the same version and file. A second MCP result is a permanent failure as before, and any other security failure (canary, command, file, web, …) is not retried. The MCP refusal on a real summary call is unchanged.

## 0.0.12

### 한국어

- Codex CLI 0.170을 도구 차단 확인 버전에 넣었습니다. Codex가 0.170으로 자동 업데이트된 뒤 확인 전 버전으로 막혀, 녹음이 교정·요약 단계에서 멈춰 있었습니다. 확인 후 대기 중인 녹음은 자동으로 이어서 처리됩니다.

### English

- Added Codex CLI 0.170 to the tool-block verified versions. After Codex auto-updated to 0.170 it was treated as unverified and recordings waited at the correction/summary stage; they resume automatically.

## 0.0.11

### 한국어

- 화면이 빨라졌습니다. 화면·API를 맡는 엔진은 macOS 반응형 우선순위로 돌고, 받아쓰기·요약은 지금처럼 백그라운드에서 돕니다. 화면 파일은 시작할 때 메모리에 올려 두고 바뀐 것만 다시 받으며, 필요한 파일을 한 번에 받습니다. 업데이트할 때 이 설정도 바뀌고, 실패하면 이전 서비스 설정으로 되돌립니다.
- 화면을 다듬었습니다. 한국어/English 전환은 같은 너비 두 칸, 목록은 파일 이름 대신 회의 제목, 사이드바 엔진 상자는 포트 대신 상태를 보입니다. 설정 키·API 이름·대화록 줄 번호 같은 개발자용 글자를 화면에서 내렸고, 아직 쓸 수 없는 필터·탭을 숨겼습니다. 버튼·입력·칩 높이와 엔진 카드 배치를 맞췄습니다.

### English

- Faster screens. The engine's screen and API process runs at macOS interactive priority while transcription and summaries stay in the background. Static files are loaded into memory at start, revalidated instead of re-sent, and fetched in one go. Updates apply this setting and roll back to the previous service definition on failure.
- Polished screens: equal-width language switch, meeting titles instead of file names in lists, engine status instead of a port in the sidebar, developer text (setting keys, API names, transcript line IDs) moved out of view, unavailable filters and tabs hidden, consistent control heights and engine cards.

## 0.0.10

### 한국어

- 이전 형식 노트의 게시 차단·노트 충돌은 자동 재시도하지 않고 사용자 조치를 기다립니다. 홈·작업·회의록에서 이유와 해결 방법을 안내합니다.
- 실패한 실행에 완료된 단계도 메타·해시·입력·모델 리비전·설정이 맞으면 재사용합니다. 이행된 작업의 새 산출물까지 재사용하지 못하던 문제와 자동 재시도 때 앞 단계를 다시 계산하던 문제를 고쳤습니다.
- ‘새 형식으로 바꾸기’에서 미리보고 동의하면 최신 실행 결과로 LLM 호출 없이 교체합니다. 교체 직전 볼트 밖에 다시 백업하고 사용자 속성·기존 본문 전체를 안전하게 보존합니다. 새 파일명·데일리 링크·검색을 갱신하고 중단 시 게시 저널로 복구합니다.

### English

- Old-format note publication blocks and note conflicts now wait for your action without automatic retries. Home, Jobs and Minutes explain why and what to do next.
- Completed stages from failed runs are reused when verified metadata, hashes, inputs, model revisions and settings match. Fixed migrated jobs rejecting their new artifacts and automatic retries repeating completed work.
- Preview and consent to ‘Convert to new format’ to publish the latest verified result with no LLM call. An extra outside-vault backup, your properties and the whole old body are preserved safely. Filenames, daily links and search are updated, with journaled crash recovery.

## 0.0.9

### 한국어

- 회의록·내보내기 파일 이름을 `날짜_시각_제목`으로 바꿔 같은 날 녹음도 파일명 내림차순으로 찾을 수 있습니다. 메모는 시각 뒤에 `메모_`가 붙습니다.
- 기존 엔진 형식 이름은 다음 게시(완료한 작업의 이어 하기 포함) 때 제목 부분을 보존하며 바뀝니다. 직접 정한 이름과 충돌 파일은 건드리지 않고, 게시 저널로 중단 후 복구하며 켜 둔 데일리 노트 링크도 갱신합니다.
- Obsidian Bases의 최근/검토 대기 보기 모두 녹음 시각을 분까지 표시하고 최신순으로 정렬합니다. 알려진 옛 엔진 보기와 내용이 같으면 YAML 표기만 달라도 갱신하며, 내용을 고친 보기는 보존합니다.

### English

- Meeting-note and export filenames now use `date_time_title`, so filename sorting also orders recordings within a day. Memos keep `메모_` after the time.
- Old engine filenames change on the next publication, including Resume for completed jobs, keeping the existing title slug. Custom names and collisions are left alone; the publication journal recovers interrupted moves and enabled daily-note links are updated.
- Both Obsidian Bases views show recording time to the minute and sort newest first. Known old engine views are upgraded even after YAML reserialization; views with changed content are preserved.

## 0.0.8

### 한국어

- 맥서기를 새로 그렸습니다. 고양이 귀를 단 은색 도트 Mac mini입니다. 화면 캐릭터, 앱 아이콘, 메뉴 막대 아이콘, README 배너가 모두 같은 그림입니다.
- 화면의 맥서기가 가끔 눈을 깜빡이고, 녹음을 처리하는 동안은 눈을 굴리며 전원 표시등이 깜빡입니다. 오류일 때는 눈을 감고 땀을 흘립니다. macOS에서 "동작 줄이기"를 켜면 움직이지 않습니다.

### English

- Redrew the mascot 맥서기: a silver pixel Mac mini with cat ears. The screens, app icon, menu bar icon and README banners now share one drawing.
- On screen it blinks now and then, glances around with a pulsing power light while a recording is processed, and shuts its eyes with a sweat drop on errors. It stays still when macOS Reduce Motion is on.

## 0.0.7

### 한국어

- 메뉴 막대 아이콘을 바꿨습니다. 고양이 귀를 단 Mac mini 모양이고, 입은 USB-C 단자, 오른쪽 아래 점은 전원 표시등입니다. 선 대신 꽉 찬 모양이라 작은 크기에서도 잘 보입니다.

### English

- New menu bar icon: a Mac mini with cat ears, a USB-C port for a mouth and the power light at the lower right. A solid shape instead of thin outlines, so it stays legible at menu bar size.

## 0.0.6

### 한국어

- 앱 업데이트 직후 창에 "Run quietclerk open to sign in."만 뜨던 문제를 고쳤습니다. 메뉴 막대 상태를 읽을 때 한 번만 쓸 수 있는 로그인 토큰을 써 버려, 동시에 열리던 창이 로그인하지 못했습니다. 이제 메뉴 상태는 토큰 없이 서비스 등록 상태와 설치된 엔진 버전으로 표시합니다.
- 다시 여는 방법 안내에 메뉴 막대 아이콘의 ‘QuietClerk 열기’를 함께 적었습니다(이전에는 터미널 명령만 안내).

### English

- Fixed the window showing only "Run quietclerk open to sign in." right after an app update. Reading the menu bar status spent the single-use sign-in token, so a window opening at the same time could not sign in. The menu now shows the service registration and the installed engine version without a token.
- Reopen hints now mention Open QuietClerk in the menu bar icon, not only the Terminal command.

## 0.0.5

### 한국어

- 설정에서 엔진 버전·앱/CLI 설치 방식과 기록된 마지막 업데이트 시각을 확인합니다. 메뉴 막대에는 엔진 버전·상태와 별도의 앱 버전을 표시합니다.
- launchd의 제한된 PATH 밖에 설치된 omp·Codex·Claude도 알려진 사용자 bin 위치에서 찾습니다. 기존 PATH 우선순위와 버전·도구 차단 검증은 유지하며, 기존 서비스 plist는 변경하지 않습니다.

### English

- Settings shows the engine version, app/CLI installation method and last recorded successful update time. The menu bar shows engine version/status and the separate app version.
- Find omp, Codex and Claude in known per-user bin directories when launchd's limited PATH misses them. Preserve PATH precedence and version/tool-block checks without changing existing service plists.

## 0.0.4

### 한국어

- 이미 있는 모델 때문에 설치에 여유 8GB를 요구하지 않습니다. 고정 revision에서 없는 파일만 계산해 다운로드 크기 + 작업 여유 2GB를 확인하고, 이미 있는 모델은 설치 단계에 표시합니다. 메타데이터 조회 실패 시 전체 크기로 보수적으로 점검하고 로그에 남깁니다.
- 새로 설치할 때 화면·회의록 기본 언어를 Mac의 언어 설정에서 정합니다. 0.0.3은 앱이 설치한 엔진이 한국어 Mac에서도 영어로 설정됐습니다(이미 설치했다면 설정 화면에서 바꾸세요).
- 설치 기록의 한국어가 그대로 읽히고, 새로 설치할 때는 예전 버전 이행 문구를 보이지 않습니다.

### English

- Cached models no longer trigger a blanket 8 GB installation requirement. Check only missing files at pinned revisions plus 2 GB working space, and show models already present. If metadata is unavailable, conservatively check the full size and log the fallback.
- New installs take the screen and note language from the Mac's language order. In 0.0.3 an app-installed engine was set to English even on a Korean Mac (change it in Settings if you already installed).
- The installation log shows Korean as text, and fresh installs no longer print upgrade-only lines.

## 0.0.3

### 한국어

- 앱이 첫 실행 때 엔진·모델을 설치하고 로그인 서비스를 등록합니다. 터미널·Homebrew 없이 진행·경과 시간과 실패 후 다시 시도를 제공하며, 앱을 종료해도 엔진은 계속 실행됩니다.
- 앱에 버전·해시를 고정한 uv·엔진 wheel·의존성 목록과 LGPL 전용 최소 FFmpeg/ffprobe를 포함합니다. CLI 설치는 그대로 사용하고 앱 소유 엔진만 번들에 맞춰 롤백 있는 업데이트를 합니다.

### English

- The app installs the engine and models on first open and registers its login service, without Terminal or Homebrew. See stages and elapsed time, retry failures, and keep the engine running after quitting the app.
- Bundled hash-pinned uv, engine wheel/dependencies and minimal LGPL-only FFmpeg/ffprobe. Existing CLI installations stay untouched; app-owned engines follow the bundle through the rollback updater.

## 0.0.2

### 한국어

- 앱 자동 업데이트(0.0.1 → 0.0.2)를 실제로 확인하기 위한 릴리스입니다. 기능 변화는 없습니다.

### English

- Release to verify the in-app update from 0.0.1 to 0.0.2 end to end. No functional changes.

## 0.0.1

### 한국어

- 녹음 폴더를 감시해 Apple Silicon Mac에서 로컬 전사·화자 분리를 하고, 선택한 텍스트 엔진으로 교정·요약해 Obsidian 또는 Markdown 회의록으로 남깁니다.
- 로컬 웹 화면에서 처리 상태·회의록·설정을 보고, 회의록 검색과 읽기 전용 CLI를 사용할 수 있습니다.
- Mac 메뉴 막대 앱을 추가했습니다. 실행 중인 엔진 화면을 열고, 엔진이 없으면 설치 안내를 표시합니다. 엔진 설치·시작은 아직 앱에서 하지 않습니다.
- 앱 업데이트 확인·서명 검증·설치 후 재시작을 제공합니다. 자동 확인 실패는 조용히 기록하고, 메뉴에서 직접 확인할 때만 실패 안내를 표시합니다. 초기 0.0.x 앱은 ad-hoc 서명으로 배포하며 Apple 공증은 없습니다.

### English

- Watch recording folders, transcribe and separate speakers locally on an Apple Silicon Mac, then correct and summarize with your chosen text engine into Obsidian or Markdown meeting notes.
- View processing status, notes and settings in the local web interface, with note search and a read-only CLI.
- Added a Mac menu bar app that opens the running engine or shows installation instructions. The app does not yet install or start the engine.
- Check for app updates, verify their signature, install and restart. Automatic check failures are logged silently; failure messages appear only when you check from the menu. Initial 0.0.x apps use ad-hoc signing without Apple notarization.
