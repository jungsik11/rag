exports = async function(changeEvent) {
  // BSON ObjectId를 사용하기 위한 디스트럭처링
  const { ObjectId } = BSON;
  // 로그 메시지 접두사 정의
  const logPrefix = "🔎 [Embedding Trigger]";
  // 함수 시작 시간 기록
  const startTime = Date.now();

  console.log(`${logPrefix} === TRIGGER STARTED ===`);
  console.log(`${logPrefix} Operation: ${changeEvent.operationType}`);

  // 변경 이벤트에서 필요한 정보 추출
  const { fullDocument, updateDescription, operationType, documentKey } = changeEvent;

  try {
    // 1. 문서 ID 추출 및 유효성 검증
    // 문서의 고유 ID를 추출하고 유효한 ObjectId 형식인지 확인
    const docId = extractAndValidateDocumentId(documentKey, fullDocument, logPrefix);
    console.log(`${logPrefix} Document ID: ${docId}`);

    // 2. 처리 스킵 조건 확인
    // 문서 상태, 작업 유형, 업데이트 필드 등을 기반으로 처리 스킵 여부 판단
    const skipReason = checkSkipConditions(fullDocument, operationType, updateDescription, logPrefix);
    if (skipReason) {
      // 스킵 사유가 있을 경우 처리 중단 및 결과 반환
      return { status: "skipped", reason: skipReason, documentId: docId };
    }

    // 3. HTML 콘텐츠 추출
    // 문서 또는 업데이트 설명에서 HTML 콘텐츠를 추출
    const htmlContent = extractHtmlContentOptimized(operationType, fullDocument, updateDescription, logPrefix);
    if (!htmlContent) {
      // HTML 콘텐츠가 없을 경우 처리 스킵
      console.log(`${logPrefix} ⏭️ No HTML content found, skipping`);
      return { status: "skipped", reason: "no_html_content", documentId: docId };
    }

    // 4. 환경 설정 및 데이터베이스 연결
    // ConfigManager를 통해 API 키, URL 등 환경 설정 로드
    const config = ConfigManager.getInstance();
    if (!config.upstageApiKey) {
      // API 키가 없을 경우 오류 반환
      console.error(`${logPrefix} ❌ Missing UPSTAGE_API_KEY`);
      return { status: "error", error: "Missing UPSTAGE_API_KEY", documentId: docId };
    }

    // 부모 문서 및 청크 컬렉션 연결
    const parentColl = context.services
      .get(config.serviceName)
      .db(config.databaseName)
      .collection(config.parentCollectionName);

    const chunkColl = context.services
      .get(config.serviceName)
      .db(config.databaseName)
      .collection(config.chunkCollectionName);

    // 5. 처리 락 획득
    // 동시 처리 방지를 위해 문서에 대한 락을 시도
    const lockAcquired = await ProcessingLockManager.acquire(parentColl, docId, logPrefix);
    if (!lockAcquired) {
      // 락 획득 실패 시 (다른 프로세스에서 처리 중) 스킵
      return { status: "skipped", reason: "concurrent_processing", documentId: docId };
    }

    // 6. 기존 chunks 정리 (재처리 시)
    // 문서 재처리 시 기존에 생성된 청크 문서들을 삭제
    await cleanupExistingChunks(chunkColl, docId, logPrefix);

    // 7. 최종 최적화된 하이브리드 임베딩 처리
    // HTML 콘텐츠를 분석하고 의미론적 청킹 및 임베딩을 수행
    const initialProcessResult = await HybridChunkingProcessor.process(htmlContent, config, logPrefix);
    let finalResult = initialProcessResult; // initialProcessResult는 변경하지 않고 finalResult에 할당하여 사용

    // ======================================================================
    // Fallback 로직 추가: 청크가 생성되지 않았을 경우 대비
    // ======================================================================
    if (finalResult.chunks.length === 0 && htmlContent && htmlContent.trim().length > 0) {
      console.log(`${logPrefix} ⚠️ No valid chunks were generated. Creating a fallback chunk.`);
      
      // HTML 태그를 제거하고 텍스트만 추출하여 하나의 청크 생성
      const fallbackText = htmlContent.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
      
      // 최소한의 유효성 검사 (텍스트 길이가 너무 짧지 않은지)
      if (fallbackText.length >= config.minChunkSize) {
        const fallbackChunk = {
          chunk_id: 0,
          text: fallbackText,
          character_count: fallbackText.length,
          structural_weight: 0.5, // 기본값 설정
          semantic_coherence: 0.5, // 기본값 설정
          priority_score: 0.5,     // 기본값 설정
          importance_level: 'normal' // 기본값 설정
        };
        
        // 임베딩 처리
        const embeddedFallback = await EmbeddingProcessor.batchProcess([fallbackChunk], config, logPrefix);
        
        // finalResult 객체의 속성을 직접 업데이트 (새로운 객체로 재할당)
        finalResult = {
          ...initialProcessResult, // 기존 결과의 모든 속성을 복사
          chunks: embeddedFallback,
          metrics: { ...initialProcessResult.metrics, fallback_created: true },
          totalElements: initialProcessResult.totalElements || 1
        };
        
        console.log(`${logPrefix} ✅ Fallback chunk created and embedded.`);
      } else {
         console.log(`${logPrefix} ⏭️ Fallback chunk not created, content too short after cleaning.`);
      }
    }
    
    // 8. Chunk documents 생성 및 저장
    // 처리된 청크 데이터를 기반으로 MongoDB 문서 생성 및 저장
    const chunkDocuments = await createChunkDocuments(fullDocument, finalResult.chunks, docId, logPrefix);
    await saveChunkDocuments(chunkColl, chunkDocuments, logPrefix);
    
    // 9. 부모 문서 상태 업데이트
    // 부모 문서의 임베딩 상태, 청크 수 등 메타데이터 업데이트
    await updateParentDocumentStatus(parentColl, docId, finalResult, operationType, startTime);
    
    // 총 처리 시간 계산
    const totalTime = Date.now() - startTime;
    console.log(`${logPrefix} ✅ Processing completed in ${totalTime}ms`);

    // 최종 성공 결과 반환
    return {
      status: "completed",
      documentId: docId,
      operationType,
      totalChunks: finalResult.chunks.length,
      processingTime: totalTime,
      performanceMetrics: finalResult.metrics
    };

  } catch (err) {
    // 처리 중 오류 발생 시 예외 처리
    console.error(`${logPrefix} ❌ Processing failed:`, err.message);
    // 오류 발생 문서의 ID 추출 (오류 발생 전 추출된 docId가 없을 경우 대비)
    const docId = extractAndValidateDocumentId(documentKey, fullDocument, logPrefix);
    
    // 부모 문서 컬렉션 재연결 (오류 핸들링 외부에서 사용될 수 있음)

    const parentColl = context.services
      .get(config.serviceName)
      .db(config.databaseName)
      .collection(config.parentCollectionName);

    // 부모 문서의 상태를 'failed'로 업데이트
    await markProcessingFailed(parentColl, docId, err, operationType);
    
    // 실패 결과 반환
    return {
      status: "failed",
      documentId: docId,
      error: err.message,
      processingTime: Date.now() - startTime
    };
  }
};

// === 청크 문서 관리 함수들 ===

/**
 * 기존 청크 문서들을 삭제합니다.
 * 문서를 재처리할 때 이전에 생성된 청크들을 정리합니다.
 * @param {Collection} chunkColl - 청크 컬렉션 객체
 * @param {ObjectId} parentDocId - 부모 문서의 ID
 * @param {string} logPrefix - 로그 접두사
 */
async function cleanupExistingChunks(chunkColl, parentDocId, logPrefix) {
  try {
    const deleteResult = await chunkColl.deleteMany({ parent_document_id: parentDocId });
    if (deleteResult.deletedCount > 0) {
      console.log(`${logPrefix} 🗑️ Cleaned up ${deleteResult.deletedCount} existing chunks`);
    }
  } catch (error) {
    console.error(`${logPrefix} ❌ Failed to cleanup existing chunks:`, error.message);
  }
}

/**
 * 임베딩된 청크 데이터를 기반으로 새로운 청크 문서들을 생성합니다.
 * @param {object} parentDoc - 원본 부모 문서 객체
 * @param {Array<object>} chunks - 임베딩 처리된 청크 배열
 * @param {ObjectId} parentDocId - 부모 문서의 ID
 * @param {string} logPrefix - 로그 접두사
 * @returns {Array<object>} 생성된 청크 문서 배열
 */
async function createChunkDocuments(parentDoc, chunks, parentDocId, logPrefix) {
  const chunkDocuments = [];
  
  // extractEssentialMetadata 함수는 사용되지 않으므로 제거합니다.
  // const essentialMetadata = extractEssentialMetadata(parentDoc); 
  
  for (let i = 0; i < chunks.length; i++) {
    const chunk = chunks[i];
    
    const chunkDoc = {
      _id: new BSON.ObjectId(), // 새로운 ObjectId 생성
      parent_document_id: parentDocId, // 부모 문서 ID 참조
      chunk_id: `${parentDocId.toString()}_chunk_${i}`, // 청크 고유 ID
      text: chunk.text, // 청크 텍스트 내용
      embedding: chunk.embedding, // 청크 임베딩 벡터
      
      // 필수 메타데이터 복사 (extractEssentialMetadata 함수 제거에 따라 관련 코드도 제거)
      //...essentialMetadata,
      
      // 청크 특성 정보
      chunk_index: i, // 청크 인덱스
      character_count: chunk.character_count || chunk.text.length, // 문자 수
      structural_weight: chunk.structural_weight || 0, // 구조적 중요도 가중치
      semantic_coherence: chunk.semantic_coherence || 0, // 의미론적 일관성
      importance_level: chunk.importance_level || 'normal', // 중요도 레벨
      
      // 하이브리드 검색을 위한 필드
      keywords: extractKeywords(chunk.text), // 키워드 추출
      section_type: determineSecrtionType(chunk), // 섹션 타입 결정
      
      // 타임스탬프
      created_at: new Date(), // 생성 시간
      updated_at: new Date() // 업데이트 시간
    };
    
    chunkDocuments.push(chunkDoc);
  }
  
  console.log(`${logPrefix} 📄 Created ${chunkDocuments.length} chunk documents`);
  return chunkDocuments;
}

/**
 * 주어진 텍스트에서 키워드를 추출합니다.
 * 기본적인 전처리(소문자 변환, 특수문자 제거, 불용어 제거) 후 빈도수 기반으로 상위 10개 키워드를 반환합니다.
 * @param {string} text - 키워드를 추출할 텍스트
 * @returns {Array<string>} 추출된 키워드 배열
 */
function extractKeywords(text) {
  // 간단한 키워드 추출 로직 (실제로는 더 정교한 NLP 처리 필요)
  const words = text.toLowerCase()
    .replace(/[^\w\s가-힣]/g, ' ') // 특수문자 제거
    .split(/\s+/) // 공백 기준으로 분리
    .filter(word => word.length > 2) // 2자 이하 단어 제거
    .filter(word => !isStopWord(word)); // 불용어 제거
  
  // 빈도수 기반 상위 키워드 선택
  const wordFreq = {};
  words.forEach(word => {
    wordFreq[word] = (wordFreq[word] || 0) + 1;
  });
  
  return Object.entries(wordFreq)
    .sort((a, b) => b[1] - a[1]) // 빈도수 내림차순 정렬
    .slice(0, 10) // 상위 10개 선택
    .map(([word]) => word); // 단어만 추출
}

/**
 * 주어진 단어가 불용어인지 확인합니다.
 * @param {string} word - 확인할 단어
 * @returns {boolean} 불용어이면 true, 아니면 false
 */
function isStopWord(word) {
  // TODO: 한국어/영어 불용어 목록을 확장하거나 외부에서 관리하는 것을 고려
  const stopWords = ['이', '그', '저', '것', '수', '있', '없', '되', '하', 'the', 'is', 'at', 'which', 'on', '합니다', '입니다', '으로', '에서', '에게', '와', '과'];
  return stopWords.includes(word);
}

/**
 * 청크의 구조적 가중치와 중요도 레벨을 기반으로 섹션 타입을 결정합니다.
 * @param {object} chunk - 청크 객체
 * @returns {string} 결정된 섹션 타입 (예: 'heading', 'table', 'paragraph' 등)
 */
function determineSecrtionType(chunk) {
  if (chunk.importance_level === 'critical') return 'heading';
  if (chunk.structural_weight > 0.8) return 'title';
  if (chunk.text.includes('<table>') || chunk.text.includes('|')) return 'table'; // HTML 테이블 또는 마크다운 테이블
  if (chunk.text.includes('<ul>') || chunk.text.includes('<ol>')) return 'list'; // 목록
  return 'paragraph'; // 기본적으로 단락
}

/**
 * 생성된 청크 문서들을 MongoDB 컬렉션에 저장합니다.
 * 효율성을 위해 배치 처리(insertMany)를 사용합니다.
 * @param {Collection} chunkColl - 청크 컬렉션 객체
 * @param {Array<object>} chunkDocuments - 저장할 청크 문서 배열
 * @param {string} logPrefix - 로그 접두사
 */
async function saveChunkDocuments(chunkColl, chunkDocuments, logPrefix) {
  try {
    const batchSize = 100; // 한 번에 삽입할 문서 수
    for (let i = 0; i < chunkDocuments.length; i += batchSize) {
      const batch = chunkDocuments.slice(i, i + batchSize);
      await chunkColl.insertMany(batch, { ordered: false }); // 비순차적으로 삽입하여 오류 발생 시 다른 문서에 영향 최소화
      console.log(`${logPrefix} 💾 Saved batch ${Math.floor(i/batchSize) + 1}/${Math.ceil(chunkDocuments.length/batchSize)}`);
    }
    
    console.log(`${logPrefix} ✅ Successfully saved ${chunkDocuments.length} chunk documents`);
  } catch (error) {
    console.error(`${logPrefix} ❌ Failed to save chunk documents:`, error.message);
    throw error; // 오류 발생 시 상위 호출자에게 전파
  }
}

/**
 * 부모 문서의 상태를 'completed'로 업데이트하고 처리 메타데이터를 기록합니다.
 * @param {Collection} parentColl - 부모 문서 컬렉션 객체
 * @param {ObjectId} docId - 부모 문서의 ID
 * @param {object} result - 청킹 및 임베딩 처리 결과 (청크, 성능 메트릭 등 포함)
 * @param {string} operationType - MongoDB 변경 이벤트의 작업 유형 (insert, update 등)
 * @param {number} startTime - 처리 시작 타임스탬프
 */
async function updateParentDocumentStatus(parentColl, docId, result, operationType, startTime) {
  const totalTime = Date.now() - startTime; // 총 처리 시간 계산
  
  const updateDoc = {
    $set: {
      embedding_status: "completed", // 임베딩 상태를 완료로 설정
      embedding_timestamp: new Date(), // 완료 타임스탬프
      total_chunks: result.chunks.length, // 생성된 총 청크 수
      chunk_collection: "evidence_chunks", // 청크가 저장된 컬렉션 이름
      processing_metadata: { // 처리 관련 메타데이터
        chunking_method: "separated_collection_semantic_v12", // 청킹 방식 버전
        embedding_model: ConfigManager.getInstance().embeddingModel, // 사용된 임베딩 모델
        operation_type: operationType, // 원본 MongoDB 작업 유형
        performance_metrics: { // 성능 지표
          total_ms: totalTime, // 총 처리 시간 (ms)
          ...result.metrics, // HTML 파싱, 청킹, 임베딩 시간 등 세부 메트릭
          chunks_processed: result.chunks.length, // 처리된 청크 수
          avg_chunk_size: Math.round(result.chunks.reduce((sum, c) => sum + c.character_count, 0) / result.chunks.length), // 평균 청크 문자 수
          total_elements_analyzed: result.totalElements, // 분석된 HTML 요소 총 개수
          optimization_version: "12.0", // 최적화 버전
          chunking_strategy: "hybrid_semantic_separated_collection" // 청킹 전략
        }
      }
    },
    $unset: {
      processing_start_time: 1, // 처리 시작 시간 필드 제거
      chunks: 1 // 기존 chunks 배열 필드 제거 (별도 컬렉션에 저장되므로)
    }
  };
  
  await parentColl.updateOne({ _id: docId }, updateDoc);
}

/**
 * 부모 문서의 상태를 'failed'로 업데이트하고 오류 정보를 기록합니다.
 * @param {Collection} parentColl - 부모 문서 컬렉션 객체
 * @param {ObjectId} docId - 부모 문서의 ID
 * @param {Error} error - 발생한 오류 객체
 * @param {string} operationType - MongoDB 변경 이벤트의 작업 유형
 */
async function markProcessingFailed(parentColl, docId, error, operationType) {
  try {
    await parentColl.updateOne(
      { _id: docId },
      {
        $set: {
          embedding_status: "failed", // 임베딩 상태를 실패로 설정
          embedding_error: error.message, // 오류 메시지 기록
          embedding_timestamp: new Date(), // 오류 발생 타임스탬프
          operation_type: operationType, // 원본 MongoDB 작업 유형
          error_details: { // 오류 세부 정보
            message: error.message,
            stack: error.stack?.substring(0, 300) // 스택 트레이스 일부 기록
          }
        },
        $unset: {
          processing_start_time: 1 // 처리 시작 시간 필드 제거
        }
      }
    );
  } catch (updateError) {
    console.error(`Failed to mark error state: ${updateError.message}`);
  }
}

// === 전역 함수들 (클래스 메서드 외부에서 호출되도록 스코프 문제 해결) ===

/**
 * 문장 그룹의 의미론적 일관성을 계산합니다.
 * 문장 길이, 우선순위, 구조적 가중치 등 다차원 요소를 고려하여 일관성 점수를 반환합니다.
 * @param {Array<object>} group - 문장 객체 배열 (각 문장은 'sentence', 'priorityScore', 'structuralWeight' 등을 포함)
 * @returns {number} 0.0에서 1.0 사이의 의미론적 일관성 점수
 */
function calculateSemanticCoherence(group) {
  if (group.length <= 1) return 1.0; // 단일 문장은 항상 일관성 1.0

  // 다차원 일관성 계산을 위한 각 요소 추출
  const lengths = group.map(s => s.sentence.length);
  const priorities = group.map(s => s.priorityScore || 0);
  const structuralWeights = group.map(s => s.structuralWeight);

  // 각 요소의 평균 계산
  const avgLength = lengths.reduce((sum, len) => sum + len, 0) / lengths.length;
  const avgPriority = priorities.reduce((sum, p) => sum + p, 0) / priorities.length;
  const avgStructural = structuralWeights.reduce((sum, w) => sum + w, 0) / structuralWeights.length;

  // 각 요소의 분산 계산 (일관성 측정에 사용)
  const lengthVariance = lengths.reduce((sum, len) => sum + Math.pow(len - avgLength, 2), 0) / lengths.length;
  const priorityVariance = priorities.reduce((sum, p) => sum + Math.pow(p - avgPriority, 2), 0) / priorities.length;
  const structuralVariance = structuralWeights.reduce((sum, w) => sum + Math.pow(w - avgStructural, 2), 0) / structuralWeights.length;

  // 각 요소의 일관성 점수 계산 (분산이 작을수록 일관성 높음)
  const lengthCoherence = Math.max(0.1, 1 - (lengthVariance / (avgLength * avgLength))); // 길이에 대한 정규화된 일관성
  const priorityCoherence = Math.max(0.1, 1 - priorityVariance); // 우선순위에 대한 일관성
  const structuralCoherence = Math.max(0.1, 1 - structuralVariance); // 구조에 대한 일관성

  // 가중 평균 일관성 점수 반환
  return (lengthCoherence * 0.4 + priorityCoherence * 0.3 + structuralCoherence * 0.3);
}

/**
 * 문장 그룹을 기반으로 단일 청크 객체를 생성합니다.
 * @param {Array<object>} group - 청크로 만들 문장 객체 배열
 * @returns {object} 생성된 청크 객체
 */
function createChunkFromGroup(group) {
  const text = group.map(s => s.sentence).join(' '); // 그룹 내 모든 문장을 결합하여 텍스트 생성
  const uniqueElements = new Set(group.map(s => s.elementIndex)); // 포함된 고유 HTML 요소 수
  const avgStructuralWeight = group.reduce((sum, s) => sum + s.structuralWeight, 0) / group.length; // 평균 구조적 가중치
  const avgPriorityScore = group.reduce((sum, s) => sum + (s.priorityScore || 0), 0) / group.length; // 평균 우선순위 점수
  const dominantImportance = group[0].importanceLevel; // 그룹의 주요 중요도 레벨 (첫 번째 문장 기준)
  
  return {
    text,
    elementCount: uniqueElements.size,
    structuralWeight: avgStructuralWeight,
    semanticCoherence: calculateSemanticCoherence(group), // 의미론적 일관성 계산 (전역 함수 호출)
    priorityScore: avgPriorityScore,
    importanceLevel: dominantImportance
  };
}


// === 상수 정의 ===
// 애플리케이션 전반에 사용되는 청킹 및 임베딩 관련 고정 상수를 정의합니다.
// 이 값들은 일반적으로 환경 변수로 재정의되지 않으며, 코드 로직의 핵심 파라미터로 사용됩니다.
const CHUNKING_CONSTANTS = Object.freeze({
  MAX_HTML_SIZE: 200000, // 처리할 최대 HTML 문자 크기
  MAX_ELEMENTS: 100, // HTML 파싱 시 처리할 최대 요소 수
  MAX_INPUT_LENGTH: 4500, // 임베딩 API로 전송할 단일 문장의 최대 입력 길이
  MAX_CHUNK_INPUT_LENGTH: 3000, // 임베딩 API로 전송할 단일 청크의 최대 입력 길이
  CACHE_SIZE_LIMIT: 80, // 임베딩 캐시의 최대 항목 수
  MIN_SENTENCE_LENGTH: 20, // 유효한 문장의 최소 문자 길이 (HTML 추출 시 사용)
  MIN_WORD_COUNT: 6, // 유효한 문장의 최소 단어 수 (HTML 추출 시 사용)
  CHUNK_OVERLAP_RATIO: 0.1, // 청크 병합 시 오버랩될 비율 (10%)
  
  // HTML 태그 우선순위 및 관련 속성 정의
  TAG_PRIORITIES: Object.freeze({
    CRITICAL: { tags: ['h1'], weight: 1.0, importance: 'critical', semanticValue: 10 },
    HIGH: { tags: ['h2'], weight: 0.95, importance: 'high', semanticValue: 9 },
    MEDIUM_HIGH: { tags: ['h3', 'section', 'article'], weight: 0.85, importance: 'medium-high', semanticValue: 8 },
    MEDIUM: { tags: ['h4', 'h5'], weight: 0.75, importance: 'medium', semanticValue: 7 },
    NORMAL: { tags: ['div', 'p'], weight: 0.65, importance: 'normal', semanticValue: 6 },
    STRUCTURED: { tags: ['table', 'ul', 'ol'], weight: 0.6, importance: 'structured', semanticValue: 5 }
  }),
  
  // 의미론적 가중치 계산에 사용되는 상수
  SEMANTIC_WEIGHTS: Object.freeze({
    BASE_WEIGHTS: {
      h1: 1.0, h2: 0.95, h3: 0.85, h4: 0.75, h5: 0.65, h6: 0.55,
      section: 0.85, article: 0.9, div: 0.6, p: 0.65,
      table: 0.75, ul: 0.6, ol: 0.6
    },
    IMPORTANCE_MULTIPLIERS: {
      'critical': 1.0, 'high': 0.9, 'medium-high': 0.8,
      'medium': 0.7, 'normal': 0.6, 'structured': 0.65
    },
    BONUS_WEIGHTS: {
      'critical': 0.15, 'high': 0.12, 'medium-high': 0.1,
      'medium': 0.08, 'normal': 0.05, 'structured': 0.07
    }
  }),
  
  // 유사도 계산 임계값 및 보너스 정의
  SIMILARITY_THRESHOLDS: Object.freeze({
    HIGH_SIMILARITY: 0.7,
    MEDIUM_SIMILARITY: 0.5,
    LOW_SIMILARITY: 0.3,
    STRUCTURAL_BONUS: 0.2,
    PRIORITY_BONUS: 0.08,
    IMPORTANCE_BONUS_MAX: 0.15
  })
});

// === 설정 관리자 클래스 ===
// MongoDB Atlas 환경 변수에서 동적으로 설정 값을 가져와 관리합니다.
// 싱글톤 패턴으로 구현되어 애플리케이션 전체에서 단일 인스턴스를 사용합니다.
class ConfigManager {
  static instance = null; // 싱글톤 인스턴스 초기화

  static getInstance() {
    if (!ConfigManager.instance) {
      ConfigManager.instance = new ConfigManager();
    }
    return ConfigManager.instance;
  }
  
  constructor() {
    // 환경 변수 또는 기본값을 사용하여 설정 객체 초기화
    this.config = {
      upstageApiKey: context.values.get("UPSTAGE_API_KEY"), // Upstage API 키
      upstageBaseUrl: context.values.get("UPSTAGE_BASE_URL") || "https://api.upstage.ai/v1/embeddings", // Upstage API 기본 URL
      embeddingModel: context.values.get("EMBEDDING_MODEL") || "embedding-passage", // 사용할 임베딩 모델 이름
      maxChunkSize: parseInt(context.values.get("MAX_CHUNK_SIZE")) || 600, // 최대 청크 문자 수
      minChunkSize: parseInt(context.values.get("MIN_CHUNK_SIZE")) || 150, // 최소 청크 문자 수
      maxTotalChunks: parseInt(context.values.get("MAX_TOTAL_CHUNKS")) || 15, // 문서당 생성할 최대 청크 수
      batchSize: parseInt(context.values.get("BATCH_SIZE")) || 12, // 임베딩 API 호출 시 배치 처리할 청크 수
      requestTimeout: parseInt(context.values.get("REQUEST_TIMEOUT")) || 20000, // API 요청 타임아웃 (ms)
      minSentenceCount: parseInt(context.values.get("MIN_SENTENCE_COUNT")) || 2, // 청크 유효성 검사 시 최소 문장 수
      minWordCount: parseInt(context.values.get("MIN_WORD_COUNT")) || 5, // 청크 유효성 검사 시 최소 단어 수
      structuralElements: JSON.parse(context.values.get("STRUCTURAL_ELEMENTS") || '["h1","h2","h3","h4","h5","section","article","div","p"]'), // 구조적 중요도를 부여할 HTML 요소
      serviceName: context.values.get("SERVICE_NAME") || "detective",
      databaseName: context.values.get("DATABASE_NAME") || "detective_academy",
      parentCollectionName: context.values.get("PARENT_COLLECTION_NAME") || "evidence_documents",
      chunkCollectionName: context.values.get("CHUNK_COLLECTION_NAME") || "evidence_chunks"
    };
  }
  
  // 각 설정 값에 대한 getter 메서드
  get upstageApiKey() { return this.config.upstageApiKey; }
  get upstageBaseUrl() { return this.config.upstageBaseUrl; }
  get embeddingModel() { return this.config.embeddingModel; }
  get maxChunkSize() { return this.config.maxChunkSize; }
  get minChunkSize() { return this.config.minChunkSize; }
  get maxTotalChunks() { return this.config.maxTotalChunks; }
  get batchSize() { return this.config.batchSize; }
  get requestTimeout() { return this.config.requestTimeout; }
  get minSentenceCount() { return this.config.minSentenceCount; }
  get minWordCount() { return this.config.minWordCount; }
  get structuralElements() { return this.config.structuralElements; }
  get serviceName() { return this.config.serviceName; }
  get databaseName() { return this.config.databaseName; }
  get parentCollectionName() { return this.config.parentCollectionName; }
  get chunkCollectionName() { return this.config.chunkCollectionName; }
}

// === 유틸리티 함수들 ===

/**
 * MongoDB 문서 키 또는 전체 문서에서 ObjectId를 추출하고 유효성을 검증합니다.
 * 다양한 형식의 ID를 처리할 수 있도록 설계되었습니다.
 * @param {object} documentKey - 변경 이벤트의 documentKey 필드
 * @param {object} fullDocument - 변경 이벤트의 fullDocument 필드
 * @param {string} logPrefix - 로그 메시지 접두사
 * @returns {ObjectId} 유효한 MongoDB ObjectId
 * @throws {Error} ID가 없거나 형식이 유효하지 않을 경우
 */
function extractAndValidateDocumentId(documentKey, fullDocument, logPrefix) {
  const { ObjectId } = BSON; // BSON 라이브러리에서 ObjectId 가져오기
  
  try {
    // documentKey._id 또는 fullDocument._id에서 raw ID 추출
    const rawId = documentKey?._id ?? fullDocument?._id;
    if (!rawId) throw new Error("Missing _id"); // ID가 없을 경우 오류 발생
    
    // 다양한 ID 형식 처리
    if (typeof rawId === "object" && rawId.$oid) {
      return new ObjectId(rawId.$oid); // {$oid: "..."} 형식 처리
    } else if (typeof rawId === "string") {
      return new ObjectId(rawId); // 문자열 ObjectId 처리
    } else if (rawId instanceof ObjectId) {
      return rawId; // 이미 ObjectId 인스턴스인 경우 그대로 반환
    } else {
      throw new Error("Unsupported _id format"); // 지원되지 않는 형식인 경우 오류
    }
  } catch (e) {
    console.error(`${logPrefix} Failed to parse ObjectId: ${e.message}`);
    throw new Error(`Invalid document ID: ${e.message}`); // 파싱 오류 발생 시
  }
}

/**
 * 주어진 문서, 작업 유형 및 업데이트 설명을 기반으로 처리 스킵 조건을 확인합니다.
 * @param {object} fullDocument - 변경 이벤트의 fullDocument
 * @param {string} operationType - 변경 이벤트의 operationType
 * @param {object} updateDescription - 변경 이벤트의 updateDescription
 * @param {string} logPrefix - 로그 접두사
 * @returns {string|null} 스킵 사유 문자열 (스킵할 경우) 또는 null (스킵하지 않을 경우)
 */
function checkSkipConditions(fullDocument, operationType, updateDescription, logPrefix) {
  const status = fullDocument?.embedding_status; // 문서의 현재 임베딩 상태

  // 이미 완료된 경우 스킵
  if (status === "completed") {
    console.log(`${logPrefix} ⏭️ Already completed, skipping`);
    return "already_completed";
  }

  // 이미 처리 중인 경우 스킵
  if (status === "processing") {
    console.log(`${logPrefix} ⏭️ Currently processing, skipping`);
    return "already_processing";
  }

  // 업데이트 작업 시 임베딩 관련 필드가 업데이트되었는지 확인하여 스킵
  if (operationType === "update" && updateDescription?.updatedFields) {
    const updatedFields = Object.keys(updateDescription.updatedFields);
    // 임베딩 또는 청크 관련 필드 업데이트 여부 확인 정규식
    const hasEmbeddingFields = updatedFields.some(field => 
      /^(embedding|chunks|processing_metadata|total_chunks)/.test(field)
    );
    
    if (hasEmbeddingFields) {
      console.log(`${logPrefix} ⏭️ Embedding fields updated, skipping`);
      return "embedding_field_update";
    }
  }

  return null; // 스킵 조건에 해당하지 않음
}

/**
 * 작업 유형에 따라 HTML 콘텐츠를 최적화된 방식으로 추출합니다.
 * @param {string} operationType - MongoDB 변경 이벤트의 operationType
 * @param {object} fullDocument - 변경 이벤트의 fullDocument
 * @param {object} updateDescription - 변경 이벤트의 updateDescription
 * @param {string} logPrefix - 로그 접두사
 * @returns {string|null} 추출된 HTML 문자열 또는 null
 */
function extractHtmlContentOptimized(operationType, fullDocument, updateDescription, logPrefix) {
  // 작업 유형별 HTML 추출기 매핑
  const extractors = {
    insert: () => HtmlExtractor.fromDocument(fullDocument, logPrefix), // 삽입 시 fullDocument에서 추출
    replace: () => HtmlExtractor.fromDocument(fullDocument, logPrefix), // 교체 시 fullDocument에서 추출
    update: () => {
      // 업데이트 시 updateDescription에서 먼저 시도 후 fullDocument에서 시도
      const updateHtml = HtmlExtractor.fromUpdate(updateDescription, logPrefix);
      return updateHtml || HtmlExtractor.fromDocument(fullDocument, logPrefix);
    }
  };
  
  const extractor = extractors[operationType];
  if (!extractor) {
    console.log(`${logPrefix} Unsupported operation: ${operationType}`);
    return null; // 지원하지 않는 작업 유형
  }
  
  return extractor(); // 해당 추출기 실행
}

// === HTML 추출기 (최적화됨) ===
// MongoDB 문서에서 HTML 콘텐츠를 효과적으로 찾아 추출하는 유틸리티 클래스.
class HtmlExtractor {
  /**
   * MongoDB 문서 객체에서 HTML 콘텐츠를 추출합니다.
   * 여러 가능한 경로를 탐색하여 HTML을 찾습니다.
   * @param {object} fullDocument - 원본 MongoDB 문서
   * @param {string} logPrefix - 로그 접두사
   * @returns {string|null} 추출된 HTML 문자열 또는 null
   */
  static fromDocument(fullDocument, logPrefix) {
    if (!fullDocument) return null;
    
    // 최적화된 HTML 경로 검색 (우선순위 기반)
    const htmlPaths = [
      { path: () => fullDocument.content?.html, name: "content.html" },
      { path: () => fullDocument.html, name: "html" },
      { path: () => fullDocument.data?.content?.html, name: "data.content.html" },
      { path: () => fullDocument.content?.data?.html, name: "content.data.html" }
    ];
    
    // 직접 경로 확인
    for (const { path, name } of htmlPaths) {
      const html = path();
      if (html) {
        console.log(`${logPrefix} HTML found in ${name}`);
        return html;
      }
    }
    
    // 'elements' 배열 내에서 HTML 검색 (예: [{"content": {"html": "..."}}])
    if (Array.isArray(fullDocument.elements)) {
      const htmlElements = fullDocument.elements
        .filter(el => el?.content?.html) // content.html 필드를 가진 요소 필터링
        .map(el => el.content.html); // HTML 내용 추출
      
      if (htmlElements.length > 0) {
        console.log(`${logPrefix} HTML found in elements array`);
        return htmlElements.join('\n'); // 여러 HTML 조각을 합쳐 반환
      }
    }
    
    console.log(`${logPrefix} No HTML found in document`);
    return null; // HTML을 찾지 못함
  }
  
  /**
   * MongoDB 업데이트 설명 객체에서 HTML 콘텐츠를 추출합니다.
   * 업데이트된 필드 목록에서 HTML 문자열을 찾습니다.
   * @param {object} updateDescription - MongoDB 변경 이벤트의 updateDescription 필드
   * @param {string} logPrefix - 로그 접두사
   * @returns {string|null} 추출된 HTML 문자열 또는 null
   */
  static fromUpdate(updateDescription, logPrefix) {
    if (!updateDescription?.updatedFields) return null;
    
    const fields = updateDescription.updatedFields;
    
    // 'content.html' 필드가 직접 업데이트된 경우 우선적으로 처리
    if (fields["content.html"]) {
      console.log(`${logPrefix} HTML found in update: content.html`);
      return fields["content.html"];
    }
    
    // 그 외 필드에서 'html'을 포함하고 문자열이며 '<' 문자를 포함하는 필드 검색
    for (const [fieldPath, value] of Object.entries(fields)) {
      if (fieldPath.includes('html') && typeof value === 'string' && value.includes('<')) {
        console.log(`${logPrefix} HTML found in update field: ${fieldPath}`);
        return value;
      }
    }
    
    return null; // HTML을 찾지 못함
  }
}

// === 처리 락 관리자 ===
// 문서 처리 시 동시성 문제를 방지하기 위해 락을 획득하고 관리하는 클래스.
class ProcessingLockManager {
  /**
   * 특정 문서에 대한 처리 락을 획득합니다.
   * 문서의 `embedding_status`를 'processing'으로 업데이트하여 다른 프로세스가 해당 문서를 처리하지 못하도록 합니다.
   * @param {Collection} coll - 문서를 포함하는 MongoDB 컬렉션 객체
   * @param {ObjectId} docId - 락을 획득할 문서의 ID
   * @param {string} logPrefix - 로그 접두사
   * @returns {Promise<boolean>} 락 획득 성공 여부 (true: 성공, false: 실패)
   */
  static async acquire(coll, docId, logPrefix) {
    try {
      const result = await coll.updateOne(
        { 
          _id: docId, // 문서 ID 일치
          $or: [ // 다음 조건 중 하나를 만족해야 업데이트 (락 획득 가능)
            { embedding_status: { $exists: false } }, // embedding_status 필드가 없는 경우
            { embedding_status: { $nin: ["processing", "completed"] } } // 'processing' 또는 'completed' 상태가 아닌 경우
          ]
        },
        {
          $set: {
            embedding_status: "processing", // 상태를 'processing'으로 설정
            processing_start_time: new Date() // 처리 시작 시간 기록
          }
        }
      );

      // matchedCount가 0이면 다른 인스턴스에 의해 이미 락이 획득되었거나 처리 중
      if (result.matchedCount === 0) {
        console.log(`${logPrefix} ⏭️ Document locked by another instance`);
        return false;
      }

      console.log(`${logPrefix} 🔒 Processing lock acquired`);
      return true; // 락 획득 성공
    } catch (error) {
      console.error(`${logPrefix} Failed to acquire lock: ${error.message}`);
      return false; // 락 획득 중 오류 발생
    }
  }
}

// === 하이브리드 청킹 프로세서 ===
// HTML 콘텐츠를 의미론적으로 분석하고, 하이브리드 청킹을 수행하며, 임베딩을 생성하는 핵심 클래스.
class HybridChunkingProcessor {
  /**
   * HTML 콘텐츠를 받아 의미론적 분석, 하이브리드 청킹, 임베딩 생성을 순차적으로 처리합니다.
   * @param {string} htmlContent - 처리할 HTML 콘텐츠
   * @param {ConfigManager} config - 설정 관리자 인스턴스
   * @param {string} logPrefix - 로그 접두사
   * @returns {Promise<object>} 처리된 청크, 성능 메트릭, 총 요소 수 등을 포함하는 결과 객체
   */
  static async process(htmlContent, config, logPrefix) {
    const metrics = {}; // 성능 메트릭 저장 객체
    console.log(`${logPrefix} 🚀 Starting optimized HTML+Semantic chunking`);
    
    // 1. HTML 구조 분석
    const htmlParsingStart = Date.now();
    // HTML을 파싱하여 의미론적 구조(요소, 텍스트, 중요도 등)를 추출
    const semanticStructure = this.parseHtmlForSemanticAnalysis(htmlContent, config);
    metrics.htmlParsingTime = Date.now() - htmlParsingStart; // HTML 파싱 시간 기록
    console.log(`${logPrefix} 📄 Semantic structure analyzed: ${semanticStructure.totalElements} elements (${metrics.htmlParsingTime}ms)`);
    
    // 2. 하이브리드 청킹
    const chunkingStart = Date.now();
    // 추출된 의미론적 구조를 기반으로 청크를 생성
    const chunks = await this.performHybridChunking(semanticStructure, config, logPrefix);
    metrics.chunkingTime = Date.now() - chunkingStart; // 청킹 시간 기록
    console.log(`${logPrefix} ✂️ Hybrid chunking: ${chunks.length} chunks (${metrics.chunkingTime}ms)`);
    
    // 3. 배치 임베딩
    const embeddingStart = Date.now();
    // 생성된 청크들에 대해 임베딩을 생성 (외부 API 호출)
    const embeddedChunks = await EmbeddingProcessor.batchProcess(chunks, config, logPrefix);
    metrics.embeddingTime = Date.now() - embeddingStart; // 임베딩 시간 기록
    console.log(`${logPrefix} 🎯 Embedding complete: ${embeddedChunks.length} chunks (${metrics.embeddingTime}ms)`);

    // 메모리 정리 (더 이상 필요 없는 대규모 객체 참조 해제)
    semanticStructure.elements = null;

    return {
      chunks: embeddedChunks,
      metrics,
      totalElements: semanticStructure.totalElements
    };
  }
  
  /**
   * HTML 콘텐츠를 의미론적 분석을 위해 파싱하고 구조화된 요소들을 추출합니다.
   * 불필요한 태그 제거, 크기 제한, 우선순위 기반 요소 추출 등을 수행합니다.
   * @param {string} html - HTML 문자열
   * @param {ConfigManager} config - 설정 관리자 인스턴스
   * @returns {object} 추출된 요소 배열과 총 요소 수를 포함하는 객체
   */
  static parseHtmlForSemanticAnalysis(html, config) {
    // 크기 제한 (CHUNKING_CONSTANTS.MAX_HTML_SIZE 초과 시 잘라냄)
    if (html.length > CHUNKING_CONSTANTS.MAX_HTML_SIZE) {
      console.log("🔧 Large HTML detected, optimized truncation");
      html = html.substring(0, CHUNKING_CONSTANTS.MAX_HTML_SIZE);
    }

    // 단계별 HTML 정리 (메모리 효율적)
    // script, style 태그 제거, 주석 제거, 다중 공백 단일 공백으로 변환, 양 끝 공백 제거
    const cleaned = html
      .replace(/<script[\s\S]*?>[\s\S]*?<\/script>/gi, '')
      .replace(/<style[\s\S]*?>[\s\S]*?<\/style>/gi, '')
      .replace(/<!--[\s\S]*?-->/g, '')
      .replace(/\s+/g, ' ')
      .trim();
    
    const elements = [];
    let matchCount = 0;
    
    // CHUNKING_CONSTANTS.TAG_PRIORITIES에 정의된 우선순위별로 HTML 요소 추출
    Object.values(CHUNKING_CONSTANTS.TAG_PRIORITIES).forEach(level => {
      if (matchCount >= CHUNKING_CONSTANTS.MAX_ELEMENTS) return; // 최대 요소 수에 도달하면 중단
      
      // 정규식을 사용하여 지정된 태그와 내용을 추출
      const tagPattern = new RegExp(
        `<(${level.tags.join('|')})[^>]*>([\\s\\S]*?)<\\/\\1>`, 
        'gi'
      );
      
      let match;
      while ((match = tagPattern.exec(cleaned)) && matchCount < CHUNKING_CONSTANTS.MAX_ELEMENTS) {
        const [fullMatch, tag, content] = match;
        // HTML 내용에서 다시 HTML 태그를 제거하고 공백을 정리하여 순수 텍스트 추출
        const text = content.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
        
        if (text.length > 10) { // 최소 텍스트 길이를 만족하는 요소만 추가
          elements.push({ 
            tag, 
            text, 
            pos: match.index, // 원본 HTML에서의 위치
            length: text.length,
            depth: this.calculateDOMDepth(tag), // DOM 깊이 계산
            semanticWeight: this.calculateSemanticWeight(tag, level.weight, level.importance), // 의미론적 가중치
            priority: level.weight, // 우선순위
            importance: level.importance, // 중요도 레벨
            semanticValue: level.semanticValue, // 의미론적 값
            htmlSnippet: fullMatch.length > 400 ? fullMatch.substring(0, 400) + '...' : fullMatch // HTML 스니펫 (디버깅용)
          });
          matchCount++;
        }
      }
    });

    // 추출된 요소들을 원본 HTML에서의 위치(pos) 기준으로 정렬
    elements.sort((a, b) => a.pos - b.pos);
    
    return { 
      elements, 
      totalElements: elements.length 
    };
  }
  
  /**
   * HTML 태그의 대략적인 DOM 깊이를 계산합니다.
   * (이것은 실제 DOM 트리의 깊이가 아니라 태그의 종류에 따른 상대적인 깊이입니다.)
   * @param {string} tag - HTML 태그 이름
   * @returns {number} 계산된 DOM 깊이 값
   */
  static calculateDOMDepth(tag) {
    const depthWeights = {
      h1: 1, h2: 2, h3: 3, h4: 4, h5: 5, h6: 6,
      section: 2, article: 2, div: 3, p: 4,
      table: 2, ul: 3, ol: 3, li: 4
    };
    return depthWeights[tag] || 5; // 정의되지 않은 태그는 기본값 5
  }
  
  /**
   * 태그, 우선순위 가중치, 중요도를 기반으로 의미론적 가중치를 계산합니다.
   * @param {string} tag - HTML 태그 이름
   * @param {number} priorityWeight - 태그의 우선순위 가중치
   * @param {string} importance - 태그의 중요도 레벨 (critical, high 등)
   * @returns {number} 계산된 의미론적 가중치
   */
  static calculateSemanticWeight(tag, priorityWeight, importance) {
    // CHUNKING_CONSTANTS에서 기본 가중치 및 중요도 승수 가져오기
    const baseWeight = CHUNKING_CONSTANTS.SEMANTIC_WEIGHTS.BASE_WEIGHTS[tag] || 0.5;
    const importanceMultiplier = CHUNKING_CONSTANTS.SEMANTIC_WEIGHTS.IMPORTANCE_MULTIPLIERS[importance] || 0.6;
    
    // 세 가지 요소(기본 가중치, 우선순위 가중치, 중요도 승수)의 가중 평균 계산
    return (baseWeight * 0.4 + priorityWeight * 0.4 + importanceMultiplier * 0.2);
  }
  
  /**
   * 의미론적으로 분석된 HTML 구조를 기반으로 하이브리드 청킹을 수행합니다.
   * 의미론적 그룹핑, 청킹, 최적화를 포함합니다.
   * @param {object} semanticStructure - `parseHtmlForSemanticAnalysis`에서 반환된 객체
   * @param {ConfigManager} config - 설정 관리자 인스턴스
   * @param {string} logPrefix - 로그 접두사
   * @returns {Promise<Array<object>>} 처리되고 최적화된 청크 배열
   */
  static async performHybridChunking(semanticStructure, config, logPrefix) {
    const { elements } = semanticStructure;
    if (!elements || elements.length === 0) return []; // 요소가 없으면 빈 배열 반환

    console.log(`${logPrefix} 🔀 Starting hybrid chunking with semantic analysis`);

    // 1. 의미론적 그룹핑
    // 추출된 요소들을 의미론적 경계를 기준으로 그룹으로 묶음
    const semanticGroups = SemanticGrouper.createGroups(elements, config);
    console.log(`${logPrefix} 🏗️ Semantic groups: ${semanticGroups.length}`);

    // 2. 의미론적 청킹 처리
    const embeddingCache = new Map(); // 임베딩 결과를 캐시하여 중복 API 호출 방지
    const semanticChunks = [];
    
    // 각 의미론적 그룹에 대해 청킹 프로세스 수행
    for (let i = 0; i < semanticGroups.length; i++) {
      const group = semanticGroups[i];
      console.log(`${logPrefix} 🧠 Processing semantic group ${i + 1}/${semanticGroups.length}`);
      
      try {
        // 그룹 내 문장들을 의미론적 유사도 기반으로 청크로 분할
        const groupChunks = await SemanticChunker.processGroup(group, config, logPrefix, embeddingCache);
        semanticChunks.push(...groupChunks); // 생성된 청크들을 결과 배열에 추가
      } catch (error) {
        console.error(`${logPrefix} ❌ Group ${i + 1} failed:`, error.message);
        // 오류 발생 시 대체 청크 생성 시도 (처리 중단 방지)
        const fallbackChunk = this.createFallbackChunk(group, i);
        if (fallbackChunk) semanticChunks.push(fallbackChunk);
      }
    }

    // 캐시 정리 (메모리 해제)
    embeddingCache.clear();

    // 3. 최종 최적화 (오버랩 적용 및 청크 수 조절)
    const optimizedChunks = ChunkOptimizer.optimize(semanticChunks, config);
    
    // 최종 청크 형태를 반환 (필요한 속성만 포함)
    return optimizedChunks.map((chunk, idx) => ({
      chunk_id: idx,
      text: chunk.text,
      element_count: chunk.elementCount || 0,
      character_count: chunk.text.length,
      structural_weight: Math.round((chunk.structuralWeight || 0) * 100) / 100, // 소수점 두 자리로 반올림
      semantic_coherence: Math.round((chunk.semanticCoherence || 0) * 100) / 100,
      priority_score: Math.round((chunk.priorityScore || 0) * 100) / 100,
      importance_level: chunk.importanceLevel || 'normal'
    }));
  }
  
  /**
   * 오류 발생 시 또는 특정 조건에서 사용될 대체(fallback) 청크를 생성합니다.
   * @param {Array<object>} elements - 대체 청크를 생성할 요소 배열
   * @param {number} index - 그룹 또는 요소의 인덱스 (참고용)
   * @returns {object|null} 생성된 대체 청크 객체 또는 null
   */
  static createFallbackChunk(elements, index) {
    if (!elements || elements.length === 0) return null;
    
    const text = elements.map(el => el.text || '').join(' ').trim();
    // 평균 우선순위 점수 계산
    const avgPriority = elements.reduce((sum, el) => sum + (el.priority || 0), 0) / elements.length;
    // 그룹의 첫 번째 요소의 중요도 레벨을 대표 중요도 레벨로 설정
    const dominantImportance = elements[0]?.importance || 'normal';
    
    if (text.length < 30) return null; // 텍스트 길이가 너무 짧으면 청크로 만들지 않음
    
    return {
      text,
      elementCount: elements.length,
      structural_weight: 0.5, // 기본 구조적 가중치
      semantic_coherence: 0.5, // 기본 의미론적 일관성
      priority_score: avgPriority,
      importance_level: dominantImportance
    };
  }
}

// === 의미론적 그룹핑 ===
// HTML 요소들을 의미론적 경계를 기반으로 논리적인 그룹으로 묶는 클래스.
class SemanticGrouper {
  /**
   * HTML 요소들을 의미론적 기준에 따라 그룹으로 나눕니다.
   * 헤딩 변경, 중요도 레벨 변화, 구조적 경계 요소 등을 기준으로 그룹을 나눕니다.
   * @param {Array<object>} elements - 의미론적 분석을 위해 추출된 요소 배열
   * @param {ConfigManager} config - 설정 관리자 인스턴스
   * @returns {Array<Array<object>>} 의미론적 그룹으로 분할된 요소 배열의 배열
   */
  static createGroups(elements, config) {
    const groups = [];
    let currentGroup = []; // 현재 처리 중인 그룹
    let currentImportance = ''; // 현재 그룹의 중요도 레벨
    let currentPriority = 0; // 현재 그룹의 우선순위
    
    // 적응적 그룹 크기 계산
    // maxChunkSize의 90% 또는 요소 수에 비례한 크기로 최대 그룹 크기를 설정
    const semanticMaxSize = Math.min(
      config.maxChunkSize * 0.9, 
      Math.max(500, elements.length * 6)
    );

    for (const element of elements) {
      // 현재 요소가 의미론적 경계인지 판단
      const isSemanticBoundary = this.isSemanticBoundary(
        element, 
        currentImportance, 
        currentPriority
      );
      
      // 의미론적 경계이고 현재 그룹에 요소가 있을 경우, 현재 그룹을 완료하고 새 그룹 시작
      if (isSemanticBoundary && currentGroup.length > 0) {
        groups.push(currentGroup);
        currentGroup = [];
      }
      
      currentGroup.push(element); // 현재 요소를 그룹에 추가
      currentImportance = element.importance; // 현재 중요도 업데이트
      currentPriority = element.priority || 0; // 현재 우선순위 업데이트
      
      // 크기 제한 확인: 그룹의 총 텍스트 길이가 semanticMaxSize를 초과하면 그룹 완료
      const groupSize = currentGroup.reduce((sum, el) => sum + el.text.length, 0);
      if (groupSize > semanticMaxSize) {
        groups.push(currentGroup);
        currentGroup = [];
      }
    }
    
    // 루프 종료 후 남은 요소가 있으면 마지막 그룹으로 추가
    if (currentGroup.length > 0) {
      groups.push(currentGroup);
    }
    
    return groups;
  }
  
  /**
   * 주어진 요소가 의미론적 그룹의 경계가 되는지 판단합니다.
   * @param {object} element - 판단할 HTML 요소 객체
   * @param {string} currentImportance - 현재 그룹의 중요도 레벨
   * @param {number} currentPriority - 현재 그룹의 우선순위
   * @returns {boolean} 의미론적 경계이면 true, 아니면 false
   */
  static isSemanticBoundary(element, currentImportance, currentPriority) {
    // 헤딩 태그 (h1-h6)는 항상 의미론적 경계로 간주
    if (/^h[1-6]$/.test(element.tag)) return true;
    
    // 중요도 레벨이 이전 요소와 다를 경우 경계 (초기 상태가 아닐 때만)
    if (element.importance !== currentImportance && currentImportance !== '') return true;
    
    // 우선순위에 큰 변화가 있을 경우 경계 (0.15 이상 차이)
    if (Math.abs((element.priority || 0) - currentPriority) > 0.15) return true;
    
    // 특정 구조적 경계 요소 (section, article, table)는 항상 경계
    return ['section', 'article', 'table'].includes(element.tag);
  }
}

// === 의미론적 청킹 (semantic distance 기반) ===
// 의미론적 유사도를 기반으로 문장들을 청크로 분할하는 클래스.
class SemanticChunker {
  /**
   * 주어진 요소 그룹을 기반으로 의미론적 청킹을 수행합니다.
   * 문장 추출, 임베딩 생성, 적응적 그룹핑, 의미론적 병합 과정을 거칩니다.
   * @param {Array<object>} elements - 청킹할 요소 그룹 (SemanticGrouper에서 생성)
   * @param {ConfigManager} config - 설정 관리자 인스턴스
   * @param {string} logPrefix - 로그 접두사
   * @param {Map} embeddingCache - 임베딩 캐시 (성능 최적화)
   * @returns {Promise<Array<object>>} 생성된 청크 배열
   */
  static async processGroup(elements, config, logPrefix, embeddingCache) {
    if (elements.length === 0) return []; // 요소가 없으면 빈 배열 반환
    
    // 1. 문장 추출 및 필터링
    // 각 요소에서 문장을 추출하고 품질 기준(최소 길이, 단어 수)에 따라 필터링
    const sentences = this.extractQualitySentences(elements);
    if (sentences.length === 0) return []; // 유효한 문장이 없으면 빈 배열 반환

    // 2. 문장 수 제한 (품질 우선)
    // 너무 많은 문장이 있을 경우, 고품질 문장만 선택하여 처리 (성능 최적화)
    const limitedSentences = this.limitSentencesByQuality(sentences, logPrefix);

    // 3. 임베딩 생성 (캐싱 적용)
    let embeddings;
    try {
      // 선택된 문장들의 임베딩을 생성 (캐시 활용)
      embeddings = await EmbeddingGenerator.generateCached(
        limitedSentences.map(s => s.sentence), // 문장 텍스트만 추출
        config, 
        logPrefix,
        embeddingCache
      );
    } catch (error) {
      console.error(`${logPrefix} ❌ Embedding failed:`, error.message);
      // 임베딩 실패 시 대체 청크 반환
      return [HybridChunkingProcessor.createFallbackChunk(elements, 0)].filter(Boolean);
    }

    // 4. 적응적 그룹핑 및 의미론적 병합
    // 임베딩된 문장들 간의 유사도를 기반으로 문장 그룹을 형성
    const sentenceGroups = this.performAdaptiveGrouping(limitedSentences, embeddings, config);
    // 형성된 문장 그룹들을 의미론적 일관성을 고려하여 최종 청크로 병합
    const finalChunks = this.performSemanticMerging(sentenceGroups, config);
    
    // 유효성 검사를 통과한 청크만 필터링하여 반환
    return finalChunks.filter(chunk => ChunkValidator.isValid(chunk, config));
  }
  
  /**
   * HTML 요소에서 유효하고 품질이 좋은 문장들을 추출합니다.
   * @param {Array<object>} elements - 문장을 추출할 HTML 요소 배열
   * @returns {Array<object>} 추출된 문장 객체 배열
   */
  static extractQualitySentences(elements) {
    const sentences = [];
    
    elements.forEach((element, elementIndex) => {
      // TextProcessor를 사용하여 요소 텍스트를 문장으로 분리
      const elementSentences = TextProcessor.splitIntoSentences(element.text);
      elementSentences.forEach(sentence => {
        // CHUNKING_CONSTANTS에 정의된 최소 문장 길이 및 단어 수 기준을 충족하는 문장만 추가
        if (sentence.length >= CHUNKING_CONSTANTS.MIN_SENTENCE_LENGTH && 
            sentence.split(/\s+/).length >= CHUNKING_CONSTANTS.MIN_WORD_COUNT) {
          sentences.push({
            sentence, // 문장 텍스트
            elementIndex, // 원본 요소 인덱스
            element, // 원본 요소 객체 참조
            structuralWeight: element.semanticWeight, // 요소의 의미론적 가중치
            priorityScore: element.priority || 0, // 요소의 우선순위 점수
            importanceLevel: element.importance, // 요소의 중요도 레벨
            semanticValue: element.semanticValue || 0 // 요소의 의미론적 값
          });
        }
      });
    });
    
    return sentences;
  }
  
  /**
   * 문장 배열에서 품질이 가장 높은 일정 수의 문장만 선택합니다.
   * @param {Array<object>} sentences - 문장 객체 배열
   * @param {string} logPrefix - 로그 접두사
   * @returns {Array<object>} 제한된 수의 고품질 문장 배열
   */
  static limitSentencesByQuality(sentences, logPrefix) {
    // 최대 문장 수를 30개로 제한하되, 최소 10개 또는 원본 문장 수에 따라 조절
    const maxSentences = Math.min(30, Math.max(10, sentences.length));
    if (sentences.length <= maxSentences) return sentences; // 제한할 필요가 없으면 원본 반환
    
    console.log(`${logPrefix} ⚠️ Selecting ${maxSentences} highest quality sentences`);
    
    // 다중 기준(의미론적 값, 우선순위 점수, 구조적 가중치)에 따라 문장을 정렬하여 고품질 문장 선택
    sentences.sort((a, b) => {
      if (a.semanticValue !== b.semanticValue) return b.semanticValue - a.semanticValue; // 의미론적 값 내림차순
      if (a.priorityScore !== b.priorityScore) return b.priorityScore - a.priorityScore; // 우선순위 점수 내림차순
      return b.structuralWeight - a.structuralWeight; // 구조적 가중치 내림차순
    });
    
    return sentences.slice(0, maxSentences); // 상위 maxSentences 개수만큼 잘라냄
  }
  
  /**
   * 임베딩된 문장들 간의 유사도를 기반으로 적응적 그룹핑을 수행합니다.
   * @param {Array<object>} sentences - 임베딩된 문장 객체 배열
   * @param {Array<Array<number>>} embeddings - 각 문장에 해당하는 임베딩 벡터 배열
   * @param {ConfigManager} config - 설정 관리자 인스턴스
   * @returns {Array<Array<object>>} 그룹으로 묶인 문장 배열의 배열
   */
  static performAdaptiveGrouping(sentences, embeddings, config) {
    if (sentences.length === 0) return [];
    
    // 문장 간 유사도 계산 (인접한 문장 쌍에 대해 코사인 유사도 계산)
    const similarities = [];
    for (let i = 0; i < embeddings.length - 1; i++) {
      similarities.push(SimilarityCalculator.cosineSimilarity(embeddings[i], embeddings[i + 1]));
    }
    
    // IQR (사분위 범위) 기반으로 유사도 임계값을 동적으로 계산
    const adaptiveThreshold = StatisticsUtil.calculateAdaptiveThreshold(similarities);
    console.log(`🧠 Adaptive threshold: ${adaptiveThreshold.toFixed(3)}`);
    
    const groups = [];
    let currentGroup = [sentences[0]]; // 첫 번째 문장으로 초기 그룹 시작
    
    for (let i = 1; i < sentences.length; i++) {
      const similarity = similarities[i - 1]; // 현재 문장과 이전 문장 간의 유사도
      // 구조적, 우선순위, 중요도 보너스 계산
      const bonuses = BonusCalculator.calculateAllBonuses(sentences[i - 1], sentences[i]);
      const adjustedSimilarity = similarity + bonuses.total; // 보너스를 적용한 조정된 유사도
      
      // 그룹핑 조건:
      // 1. 조정된 유사도가 적응적 임계값 이상이거나
      // 2. 현재 그룹의 텍스트 길이가 최소 청크 크기 미만일 경우 (작은 그룹은 병합 시도)
      const shouldGroup = adjustedSimilarity >= adaptiveThreshold || 
                         this.getTotalTextLength(currentGroup) < config.minChunkSize;
      
      if (shouldGroup) {
        currentGroup.push(sentences[i]); // 현재 문장을 그룹에 추가
      } else {
        // 그룹핑 조건 불만족 시
        if (this.getTotalTextLength(currentGroup) >= config.minChunkSize) {
          // 현재 그룹이 최소 크기를 만족하면 그룹 완료
          groups.push(currentGroup);
          currentGroup = [sentences[i]]; // 새 그룹 시작
        } else {
          // 최소 크기를 만족하지 못하면 강제로 현재 문장을 그룹에 추가 (그룹이 너무 작아지는 것 방지)
          currentGroup.push(sentences[i]);
        }
      }
      
      // 크기 제한: 현재 그룹의 텍스트 길이가 최대 청크 크기를 초과하면, 이전 문장까지를 그룹으로 완료하고 새 그룹 시작
      if (this.getTotalTextLength(currentGroup) > config.maxChunkSize) {
        groups.push(currentGroup.slice(0, -1)); // 마지막 문장을 제외하고 그룹 완료
        currentGroup = [sentences[i]]; // 마지막 문장으로 새 그룹 시작
      }
    }
    
    // 루프 종료 후 남은 그룹이 있으면 추가
    if (currentGroup.length > 0) {
      groups.push(currentGroup);
    }
    
    return groups;
  }
  
  /**
   * 문장 그룹들을 의미론적 일관성을 고려하여 병합하고 최종 청크를 형성합니다.
   * @param {Array<Array<object>>} groups - 문장 그룹 배열
   * @param {ConfigManager} config - 설정 관리자 인스턴스
   * @returns {Array<object>} 최종 청크 배열
   */
  static performSemanticMerging(groups, config) {
    if (groups.length <= 1) return groups.map(createChunkFromGroup); // 그룹이 하나 이하면 바로 청크로 변환하여 반환
    
    const chunks = [];
    let i = 0;
    
    while (i < groups.length) {
      let currentChunk = groups[i];
      
      // 다음 그룹이 존재하고 병합 가능성 확인
      if (i + 1 < groups.length) {
        const nextChunk = groups[i + 1];
        const currentSize = this.getTotalTextLength(currentChunk);
        const nextSize = this.getTotalTextLength(nextChunk);
        const mergedSize = currentSize + nextSize;
        
        if (mergedSize <= config.maxChunkSize) { // 병합 시 최대 청크 크기를 초과하지 않는 경우에만 시도
          const semanticSimilarity = SimilarityCalculator.calculateGroupSimilarity(currentChunk, nextChunk); // 그룹 간 유사도 계산
          // 병합 조건:
          // 1. 현재/다음 청크가 최소 크기 미만이거나
          // 2. 그룹 간 의미론적 유사도가 높을 경우 (CHUNKING_CONSTANTS.SIMILARITY_THRESHOLDS.HIGH_SIMILARITY 이상)
          const shouldMerge = currentSize < config.minChunkSize || 
                             nextSize < config.minChunkSize ||
                             semanticSimilarity > CHUNKING_CONSTANTS.SIMILARITY_THRESHOLDS.HIGH_SIMILARITY;
          
          if (shouldMerge) {
            currentChunk = [...currentChunk, ...nextChunk]; // 그룹 병합
            i++; // 다음 그룹도 처리했으므로 인덱스 증가
          }
        }
      }
      
      chunks.push(createChunkFromGroup(currentChunk)); // 현재 그룹을 청크로 생성하여 추가 (전역 함수 사용)
      i++;
    }
    
    return chunks;
  }
  
  /**
   * 문장 그룹의 총 텍스트 길이를 계산합니다.
   * @param {Array<object>} group - 문장 객체 배열
   * @returns {number} 총 텍스트 길이 (문자 수)
   */
  static getTotalTextLength(group) {
    return group.reduce((sum, sentence) => sum + sentence.sentence.length, 0);
  }
}

// === 유틸리티 클래스들 (재사용성 강화) ===

// 텍스트 처리에 필요한 유틸리티 함수들을 제공하는 클래스.
class TextProcessor {
  /**
   * 주어진 텍스트를 문장으로 분리합니다.
   * 한국어와 영어 문장 부호 및 패턴을 인식하여 문장을 나눕니다.
   * @param {string} text - 문장으로 분리할 텍스트
   * @returns {Array<string>} 분리된 문장 문자열 배열
   */
  static splitIntoSentences(text) {
    // 한국어 및 영어 문장 분리 (더 강건한 로직을 위해 개선될 수 있음)
    // - (?<=[.?!])\s+(?=[A-Z가-힣]) : 영어/한글 문장 부호 뒤 공백 + 대문자/한글 시작
    // - |(?<=[다니까요습니다])\s+(?=[가-힣]) : 한국어 종결어미 뒤 공백 + 한글 시작 (부분적)
    // - |(?<=[。？！])\s+ : 한국어 문장 부호 뒤 공백
    const sentences = text
      .split(/(?<=[.?!])\s+(?=[A-Z가-힣])|(?<=[다니까요습니다])\s+(?=[가-힣])|(?<=[。？！])\s+/g)
      .map(s => s.trim()) // 각 문장의 앞뒤 공백 제거
      .filter(s => s.length > 6 && s.split(/\s+/).length >= 2); // 유효성 검사

    // TODO: 한국어 문장 분리 정확도 향상을 위한 추가 로직 고려 (예: KoNLPy와 유사한 JS 라이브러리 사용 불가 시 규칙 기반 확장)
    return sentences;
  }
}

// 임베딩 벡터 간의 유사도를 계산하는 유틸리티 클래스.
class SimilarityCalculator {
  /**
   * 두 임베딩 벡터 간의 코사인 유사도를 계산합니다.
   * @param {Array<number>} vecA - 첫 번째 임베딩 벡터
   * @param {Array<number>} vecB - 두 번째 임베딩 벡터
   * @returns {number} -1.0에서 1.0 사이의 코사인 유사도 값
   */
  static cosineSimilarity(vecA, vecB) {
    try {
      // 유효성 검사: 벡터가 존재하고 길이가 같은지 확인
      if (!vecA || !vecB || vecA.length !== vecB.length) return 0;
      
      let dot = 0, normA = 0, normB = 0; // 내적, 벡터 A의 크기 제곱, 벡터 B의 크기 제곱
      
      // 내적 및 각 벡터의 크기 제곱 계산
      for (let i = 0; i < vecA.length; i++) {
        const a = vecA[i];
        const b = vecB[i];
        dot += a * b;
        normA += a * a;
        normB += b * b;
      }
      
      const normProduct = Math.sqrt(normA * normB); // 두 벡터 크기의 곱
      if (normProduct === 0) return 0; // 0으로 나누는 경우 방지 (하나 이상의 벡터가 0 벡터일 때)
      
      const similarity = dot / normProduct; // 코사인 유사도 계산
      return Math.max(-1, Math.min(1, similarity)); // -1에서 1 사이 값으로 클램핑
    } catch (error) {
      // 계산 중 오류 발생 시 0 반환 (예외 처리)
      return 0;
    }
  }
  
  /**
   * 두 문장 그룹 간의 의미론적 유사도를 계산합니다.
   * 우선순위, 구조적 가중치, 중요도 레벨 일치 여부를 종합적으로 고려합니다.
   * @param {Array<object>} group1 - 첫 번째 문장 그룹
   * @param {Array<object>} group2 - 두 번째 문장 그룹
   * @returns {number} 계산된 그룹 유사도 값
   */
  static calculateGroupSimilarity(group1, group2) {
    // 각 그룹의 평균 우선순위 점수 계산
    const avgPriority1 = group1.reduce((sum, s) => sum + (s.priorityScore || 0), 0) / group1.length;
    const avgPriority2 = group2.reduce((sum, s) => sum + (s.priorityScore || 0), 0) / group2.length;
    
    // 각 그룹의 평균 구조적 가중치 계산
    const avgStructural1 = group1.reduce((sum, s) => sum + s.structuralWeight, 0) / group1.length;
    const avgStructural2 = group2.reduce((sum, s) => sum + s.structuralWeight, 0) / group2.length;
    
    // 두 그룹의 중요도 레벨이 일치하는지 여부 (일치하면 1, 아니면 0)
    const importanceMatch = group1[0].importanceLevel === group2[0].importanceLevel ? 1 : 0;
    
    // 우선순위 유사도 (차이가 작을수록 유사도 높음)
    const prioritySimilarity = 1 - Math.abs(avgPriority1 - avgPriority2);
    // 구조적 유사도 (차이가 작을수록 유사도 높음)
    const structuralSimilarity = 1 - Math.abs(avgStructural1 - avgStructural2);
    
    // 세 가지 유사도 지표를 가중 평균하여 최종 그룹 유사도 계산
    return (prioritySimilarity * 0.4 + structuralSimilarity * 0.4 + importanceMatch * 0.2);
  }
}

// 통계 관련 유틸리티 함수들을 제공하는 클래스.
class StatisticsUtil {
  /**
   * 주어진 유사도 배열에서 IQR(사분위 범위)을 기반으로 적응적 임계값을 계산합니다.
   * @param {Array<number>} similarities - 유사도 값 배열
   * @returns {number} 계산된 적응적 임계값
   */
  static calculateAdaptiveThreshold(similarities) {
    // 유사도 배열을 오름차순으로 정렬
    const sortedSims = [...similarities].sort((a, b) => a - b);
    
    // 25분위수 (Q1), 중앙값 (Q2), 75분위수 (Q3) 계산
    const q25 = sortedSims[Math.floor(sortedSims.length * 0.25)] || 0.4;
    const median = sortedSims[Math.floor(sortedSims.length * 0.5)] || 0.5;
    const q75 = sortedSims[Math.floor(sortedSims.length * 0.75)] || 0.6;
    
    const iqr = q75 - q25; // IQR 계산
    // IQR을 활용하여 임계값 조정. (중앙값 - 0.5 * IQR)을 기반으로 하며,
    // 최소 0.4, 최대 0.7 사이로 클램핑하여 너무 극단적인 값이 되는 것을 방지
    return Math.max(0.4, Math.min(0.7, median - iqr * 0.5));
  }
}

// 유사도 계산에 추가될 보너스 값들을 계산하는 클래스.
class BonusCalculator {
  /**
   * 두 문장 간의 모든 보너스(구조적, 우선순위, 중요도)를 계산하여 합산합니다.
   * @param {object} sentence1 - 첫 번째 문장 객체
   * @param {object} sentence2 - 두 번째 문장 객체
   * @returns {object} 각 보너스 값과 총 합을 포함하는 객체
   */
  static calculateAllBonuses(sentence1, sentence2) {
    const structural = this.calculateStructuralBonus(sentence1, sentence2);
    const priority = this.calculatePriorityBonus(sentence1, sentence2);
    const importance = this.calculateImportanceBonus(sentence1, sentence2);
    
    return {
      structural,
      priority,
      importance,
      total: structural + priority + importance // 모든 보너스 합계
    };
  }
  
  /**
   * 두 문장 간의 구조적 보너스를 계산합니다.
   * 동일한 HTML 요소에 속하거나 인접한 요소에 속할 경우 보너스를 부여합니다.
   * @param {object} sentence1 - 첫 번째 문장 객체
   * @param {object} sentence2 - 두 번째 문장 객체
   * @returns {number} 구조적 보너스 값
   */
  static calculateStructuralBonus(sentence1, sentence2) {
    // 동일한 요소 인덱스에 속할 경우 CHUNKING_CONSTANTS에 정의된 구조적 보너스 적용
    if (sentence1.elementIndex === sentence2.elementIndex) {
      return sentence1.structuralWeight * CHUNKING_CONSTANTS.SIMILARITY_THRESHOLDS.STRUCTURAL_BONUS;
    }
    
    // 인접한 요소에 속할 경우 작은 보너스 적용
    if (Math.abs(sentence1.elementIndex - sentence2.elementIndex) === 1) {
      return 0.1;
    }
    
    return 0; // 그 외의 경우 보너스 없음
  }
  
  /**
   * 두 문장 간의 우선순위 보너스를 계산합니다.
   * 우선순위 점수 차이가 작을 경우 보너스를 부여합니다.
   * @param {object} sentence1 - 첫 번째 문장 객체
   * @param {object} sentence2 - 두 번째 문장 객체
   * @returns {number} 우선순위 보너스 값
   */
  static calculatePriorityBonus(sentence1, sentence2) {
    const priorityDiff = Math.abs((sentence1.priorityScore || 0) - (sentence2.priorityScore || 0));
    // 우선순위 차이가 0.1 미만일 경우 CHUNKING_CONSTANTS에 정의된 우선순위 보너스 적용
    return priorityDiff < 0.1 ? CHUNKING_CONSTANTS.SIMILARITY_THRESHOLDS.PRIORITY_BONUS : 0;
  }
  
  /**
   * 두 문장 간의 중요도 보너스를 계산합니다.
   * 중요도 레벨이 동일할 경우 해당 레벨에 따른 보너스를 부여합니다.
   * @param {object} sentence1 - 첫 번째 문장 객체
   * @param {object} sentence2 - 두 번째 문장 객체
   * @returns {number} 중요도 보너스 값
   */
  static calculateImportanceBonus(sentence1, sentence2) {
    if (sentence1.importanceLevel === sentence2.importanceLevel) {
      // 동일한 중요도 레벨일 경우 CHUNKING_CONSTANTS에 정의된 보너스 가중치 적용
      return CHUNKING_CONSTANTS.SEMANTIC_WEIGHTS.BONUS_WEIGHTS[sentence1.importanceLevel] || 0.05;
    }
    return 0; // 중요도 레벨이 다를 경우 보너스 없음
  }
}

// ChunkBuilder 클래스는 사용되지 않으므로 제거합니다.
// class ChunkBuilder {
//   static fromGroup(group) {
//     return createChunkFromGroup(group);
//   }
  
//   static calculateSemanticCoherence(group) {
//     return calculateSemanticCoherence(group);
//   }
// }

// 청크의 유효성을 검사하는 클래스.
class ChunkValidator {
  /**
   * 주어진 청크가 유효성 기준을 충족하는지 검사합니다.
   * 최소 길이, 단어 수, 문장 수, 유의미한 콘텐츠 비율, 고유 단어 비율 등을 검사합니다.
   * @param {object|string} chunk - 검사할 청크 객체 또는 청크 텍스트
   * @param {ConfigManager} config - 설정 관리자 인스턴스
   * @returns {boolean} 청크가 유효하면 true, 아니면 false
   */
  static isValid(chunk, config) {
    const text = chunk.text || chunk; // 청크 객체이거나 텍스트 자체일 수 있음
    
    // 최소 청크 크기 (문자 수) 검사
    if (text.length < config.minChunkSize) return false;
    
    // 최소 단어 수 검사 (설정 또는 기본값 5)
    const wordCount = text.split(/\s+/).filter(word => word.length > 0).length;
    if (wordCount < (config.minWordCount || 5)) return false; // ConfigManager의 minWordCount 기본값 사용
    
    // 최소 문장 수 검사 (설정 또는 기본값 2)
    const sentenceCount = TextProcessor.splitIntoSentences(text).length; // TextProcessor의 문장 분리 로직 활용
    if (sentenceCount < (config.minSentenceCount || 2)) return false; // ConfigManager의 minSentenceCount 기본값 사용
    
    // 유의미한 콘텐츠 비율 검사 (알파벳, 한글, 공백 외 문자 제거 후 비율 계산)
    const meaningfulContent = text.replace(/[^a-zA-Z가-힣\s]/g, '').trim();
    const meaningfulRatio = meaningfulContent.length / text.length;
    if (meaningfulRatio < 0.3) return false; // 30% 미만일 경우 유효하지 않음
    
    // 고유 단어 비율 검사 (반복적인 내용 방지)
    const words = text.split(/\s+/).filter(word => word.length > 0);
    const uniqueWords = new Set(words);
    const uniqueRatio = uniqueWords.size / words.length;
    if (uniqueRatio < 0.2) return false; // 20% 미만일 경우 유효하지 않음
    
    return true; // 모든 유효성 검사를 통과
  }
}

// 청크들을 최적화하고 오버랩을 적용하는 클래스.
class ChunkOptimizer {
  /**
   * 생성된 청크들을 최적화하고, 오버랩을 적용하며, 최종 청크 수를 조절합니다.
   * @param {Array<object>} chunks - 생성된 청크 배열
   * @param {ConfigManager} config - 설정 관리자 인스턴스
   * @returns {Array<object>} 최적화되고 오버랩이 적용된 청크 배열
   */
  static optimize(chunks, config) {
    // 유효성 검사를 통과한 청크만 필터링
    let validChunks = chunks.filter(chunk => ChunkValidator.isValid(chunk, config));
    
    // 유효한 청크 수가 maxTotalChunks보다 적으면 바로 오버랩 적용 후 반환
    if (validChunks.length <= config.maxTotalChunks) {
      return this.applyOverlap(validChunks, config);
    }
    
    // 우선순위 기반 정렬 (중요도, 의미론적 일관성, 우선순위 점수 순)
    validChunks.sort((a, b) => {
      const importanceOrder = {
        'critical': 5, 'high': 4, 'medium-high': 3,
        'medium': 2, 'normal': 1, 'structured': 1.5
      };
      
      const importanceA = importanceOrder[a.importanceLevel] || 1;
      const importanceB = importanceOrder[b.importanceLevel] || 1;
      
      if (importanceA !== importanceB) return importanceB - importanceA; // 중요도 내림차순
      if (Math.abs(a.semanticCoherence - b.semanticCoherence) > 0.1) return b.semanticCoherence - a.semanticCoherence; // 의미론적 일관성 내림차순
      return (b.priorityScore || 0) - (a.priorityScore || 0); // 우선순위 점수 내림차순
    });
    
    const optimized = [];
    // 첫 번째 청크로 시작 (가장 높은 우선순위)
    let current = { ...validChunks[0] };
    
    // maxTotalChunks에 도달할 때까지 청크 병합 또는 추가
    for (let i = 1; i < validChunks.length && optimized.length < config.maxTotalChunks; i++) {
      const next = validChunks[i];
      const combinedLength = current.text.length + next.text.length;
      
      // 현재 청크와 다음 청크를 병합해야 하는지 판단
      const shouldMerge = this.shouldMergeChunks(current, next, combinedLength, config, optimized.length);
      
      if (shouldMerge) {
        current = this.mergeChunks(current, next); // 청크 병합
      } else {
        optimized.push(current); // 병합하지 않고 현재 청크를 추가
        current = { ...next }; // 다음 청크로 이동
      }
    }
    
    // 루프 종료 후 남은 current 청크가 있으면 추가
    if (optimized.length < config.maxTotalChunks) {
      optimized.push(current);
    }
    
    return this.applyOverlap(optimized, config); // 최종적으로 오버랩 적용 후 반환
  }
  
  /**
   * 두 청크를 병합해야 하는지 판단합니다.
   * 최대 청크 크기, 중요도, 의미론적 유사성 등을 고려합니다.
   * @param {object} current - 현재 청크
   * @param {object} next - 다음 청크
   * @param {number} combinedLength - 두 청크의 합산 길이
   * @param {ConfigManager} config - 설정 관리자 인스턴스
   * @param {number} optimizedLength - 현재까지 최적화된 청크의 수
   * @returns {boolean} 병합해야 하면 true, 아니면 false
   */
  static shouldMergeChunks(current, next, combinedLength, config, optimizedLength) {
    if (combinedLength > config.maxChunkSize) return false; // 최대 청크 크기 초과 시 병합 불가
    
    const importanceMatch = current.importanceLevel === next.importanceLevel; // 중요도 레벨 일치 여부
    const semanticSimilarity = Math.abs((current.priorityScore || 0) - (next.priorityScore || 0)) < 0.15; // 우선순위 차이가 작은지 여부
    const coherenceMatch = Math.abs(current.semanticCoherence - next.semanticCoherence) < 0.2; // 의미론적 일관성 차이가 작은지 여부
    
    // 병합 조건:
    // 1. 현재/다음 청크가 최소 크기의 105% 미만일 경우 (작은 청크는 병합 선호)
    // 2. 중요도, 의미론적 유사성, 일관성이 일치하고, 최종 청크 수가 maxTotalChunks에 근접할 경우 (강제 병합하여 청크 수 줄임)
    return current.text.length < config.minChunkSize * 1.05 || 
           next.text.length < config.minChunkSize * 1.05 ||
           (importanceMatch && semanticSimilarity && coherenceMatch && optimizedLength >= config.maxTotalChunks - 2);
  }
  
  /**
   * 두 청크를 병합하여 새로운 청크를 생성합니다.
   * 텍스트를 연결하고, 속성들을 평균하거나 중요도에 따라 선택합니다.
   * @param {object} current - 현재 청크
   * @param {object} next - 다음 청크
   * @returns {object} 병합된 새로운 청크 객체
   */
  static mergeChunks(current, next) {
    const importanceOrder = {
      'critical': 5, 'high': 4, 'medium-high': 3,
      'medium': 2, 'normal': 1, 'structured': 1.5
    };
    
    return {
      text: current.text + ' ' + next.text, // 텍스트 연결
      elementCount: (current.elementCount || 0) + (next.elementCount || 0), // 요소 수 합산
      structural_weight: Math.round(((current.structural_weight + next.structural_weight) / 2) * 100) / 100, // 구조적 가중치 평균 (기존 필드명 사용)
      semantic_coherence: Math.round(Math.min(current.semantic_coherence, next.semantic_coherence) * 100) / 100, // 의미론적 일관성은 더 낮은 값 선택 (기존 필드명 사용)
      priority_score: Math.round(((current.priority_score || 0) + (next.priority_score || 0)) / 2 * 100) / 100, // 우선순위 점수 평균 (기존 필드명 사용)
      // 중요도 레벨은 더 높은 중요도를 가진 레벨로 선택
      importance_level: importanceOrder[next.importance_level] > importanceOrder[current.importance_level] 
        ? next.importance_level : current.importance_level // 기존 필드명 사용
    };
  }
  
  /**
   * 청크 배열에 지정된 비율의 오버랩을 적용합니다.
   * 각 청크의 시작 부분에 이전 청크의 끝 부분을 추가합니다.
   * @param {Array<object>} chunks - 오버랩을 적용할 청크 배열
   * @param {ConfigManager} config - 설정 관리자 인스턴스 (현재 config는 사용되지 않으나 파라미터로 유지)
   * @returns {Array<object>} 오버랩이 적용된 청크 배열
   */
  static applyOverlap(chunks, config) {
    if (chunks.length <= 1) return chunks; // 청크가 하나 이하면 오버랩 불필요
    
    const overlapRatio = CHUNKING_CONSTANTS.CHUNK_OVERLAP_RATIO; // 오버랩 비율 (예: 0.1 = 10%)
    const overlappedChunks = [];
    
    for (let i = 0; i < chunks.length; i++) {
      const chunk = { ...chunks[i] }; // 원본 청크 복사
      
      if (i > 0) {
        // 첫 번째 청크가 아닐 경우에만 이전 청크의 끝 부분 추가
        const prevChunk = chunks[i - 1];
        const overlapLength = Math.floor(prevChunk.text.length * overlapRatio); // 오버랩할 길이 계산
        const overlapText = prevChunk.text.substring(prevChunk.text.length - overlapLength); // 이전 청크의 끝 부분 텍스트 추출
        chunk.text = overlapText + ' ' + chunk.text; // 현재 청크 텍스트 앞에 오버랩 텍스트 추가
        chunk.character_count = chunk.text.length; // 문자 수 업데이트
      }
      
      overlappedChunks.push(chunk);
    }
    
    return overlappedChunks;
  }
}

// === 임베딩 처리기 ===
// 외부 임베딩 API를 호출하여 청크의 임베딩 벡터를 생성하는 클래스.
class EmbeddingProcessor {
  /**
   * 청크들을 배치로 묶어 임베딩 API에 전송하고 결과를 처리합니다.
   * 동시 처리 및 재시도 로직을 포함하여 안정성을 높입니다.
   * @param {Array<object>} chunks - 임베딩을 생성할 청크 배열
   * @param {ConfigManager} config - 설정 관리자 인스턴스
   * @param {string} logPrefix - 로그 접두사
   * @returns {Promise<Array<object>>} 임베딩이 추가된 청크 배열
   */
  static async batchProcess(chunks, config, logPrefix) {
    const results = [];
    const batches = [];
    
    // 최적화된 배치 크기 계산 (청크의 평균 길이에 따라 동적으로 조절)
    const avgChunkSize = chunks.reduce((sum, c) => sum + c.text.length, 0) / chunks.length;
    // 배치 크기는 config.batchSize와 (18000 / 평균 청크 크기) 중 작은 값으로 설정. 최소 2개.
    const finalBatchSize = Math.min(
      config.batchSize,
      Math.max(2, Math.floor(18000 / avgChunkSize))
    );
    
    // 청크들을 계산된 배치 크기에 따라 분할
    for (let i = 0; i < chunks.length; i += finalBatchSize) {
      batches.push(chunks.slice(i, i + finalBatchSize));
    }
    
    console.log(`${logPrefix} 📦 Batch processing: ${batches.length} batches, size ${finalBatchSize}`);
    
    // 최적화된 동시 처리 (최대 2개의 배치를 동시에 처리)
    const maxConcurrent = Math.min(2, batches.length);
    
    // 배치들을 동시 처리
    for (let i = 0; i < batches.length; i += maxConcurrent) {
      const concurrentBatches = batches.slice(i, i + maxConcurrent);
      
      try {
        // 각 동시 배치에 대해 `processBatchWithRetry` 함수 호출
        const batchPromises = concurrentBatches.map(async (batch, index) => {
          const actualBatchIndex = i + index + 1; // 실제 배치 인덱스 계산
          return this.processBatchWithRetry(batch, actualBatchIndex, config, logPrefix);
        });
        
        // 모든 동시 배치가 완료될 때까지 대기
        const batchResults = await Promise.all(batchPromises);
        // 각 배치의 결과를 최종 결과 배열에 합침
        batchResults.forEach(result => results.push(...result));
        
        // 최적화된 대기 시간: 다음 배치 처리 전에 약간의 지연 (API 과부하 방지)
        if (i + maxConcurrent < batches.length) {
          const waitTime = batches.length > 4 ? 25 : 40; // 배치 수가 많으면 짧게, 적으면 길게 대기
          await new Promise(resolve => setTimeout(resolve, waitTime));
        }
      } catch (error) {
        console.error(`${logPrefix} ❌ Batch processing failed:`, error.message);
        throw error; // 배치 처리 실패 시 오류 전파
      }
    }
    
    return results;
  }
  
  /**
   * 단일 배치에 대해 임베딩 API를 호출하고, 실패 시 재시도를 수행합니다.
   * @param {Array<object>} batch - 처리할 청크 배치
   * @param {number} batchNum - 현재 배치 번호
   * @param {ConfigManager} config - 설정 관리자 인스턴스
   * @param {string} logPrefix - 로그 접두사
   * @param {number} maxRetries - 최대 재시도 횟수 (기본값 3)
   * @returns {Promise<Array<object>>} 임베딩이 추가된 배치 청크 배열
   * @throws {Error} 최대 재시도 횟수 초과 시
   */
  static async processBatchWithRetry(batch, batchNum, config, logPrefix, maxRetries = 3) {
    for (let attempt = 1; attempt <= maxRetries; attempt++) {
      try {
        const apiStartTime = Date.now();
        
        console.log(`${logPrefix} 📡 Processing batch ${batchNum} (attempt ${attempt}/${maxRetries})`);
        
        // 최적화된 입력 처리: API 입력 길이 제한을 고려하여 청크 텍스트를 자름
        const optimizedInput = batch.map(c => {
          const text = c.text;
          if (text.length > CHUNKING_CONSTANTS.MAX_CHUNK_INPUT_LENGTH) {
            // MAX_CHUNK_INPUT_LENGTH를 초과하면 앞부분 80% + 뒷부분 20%만 사용하고 중간은 "..."으로 대체
            const start = text.substring(0, CHUNKING_CONSTANTS.MAX_CHUNK_INPUT_LENGTH * 0.8);
            const end = text.substring(text.length - CHUNKING_CONSTANTS.MAX_CHUNK_INPUT_LENGTH * 0.2);
            return start + '...' + end;
          }
          return text;
        });

        // Upstage 임베딩 API 호출 (context.http 사용)
        const response = await context.http.post({
          url: config.upstageBaseUrl,
          headers: {
            Authorization: [`Bearer ${config.upstageApiKey}`],
            "Content-Type": ["application/json"],
            "Accept-Encoding": ["gzip, deflate, br"],
            "Connection": ["keep-alive"],
            "User-Agent": ["MongoDB-Atlas-Compatible/1.0"]
          },
          body: JSON.stringify({
            model: config.embeddingModel,
            input: optimizedInput,
            encoding_format: "float",
            dimensions: 4096 // 임베딩 벡터 차원 (Upstage 모델 기준)
          }),
          timeout: config.requestTimeout // 요청 타임아웃
        });

        const apiTime = Date.now() - apiStartTime; // API 응답 시간
        console.log(`${logPrefix} ✅ Batch ${batchNum} completed in ${apiTime}ms (attempt ${attempt})`);

        const responseData = JSON.parse(response.body.text()); // JSON 응답 파싱
        
        // API 응답 구조 유효성 검사
        if (!responseData.data || !Array.isArray(responseData.data)) {
          throw new Error(`Invalid API response structure`);
        }

        // 원본 청크 데이터에 임베딩 결과 추가
        const results = responseData.data.map((embeddingData, index) => ({
          ...batch[index],
          embedding: embeddingData.embedding,
          apiResponseTime: apiTime
        }));

        console.log(`${logPrefix} 📊 Batch ${batchNum} processed: ${results.length} embeddings`);
        return results; // 성공 시 결과 반환
        
      } catch (apiError) {
        console.error(`${logPrefix} ❌ Batch ${batchNum} attempt ${attempt} failed:`, apiError.message);
        
        if (attempt === maxRetries) {
          // 최대 재시도 횟수 초과 시 오류 발생
          throw new Error(`Batch ${batchNum} failed after ${maxRetries} attempts: ${apiError.message}`);
        }
        
        // 최적화된 백오프: 오류 유형에 따라 재시도 대기 시간 계산
        const waitTime = this.calculateBackoffTime(apiError, attempt);
        console.log(`${logPrefix} ⏳ Backoff: ${waitTime.toFixed(0)}ms`);
        await new Promise(resolve => setTimeout(resolve, waitTime)); // 계산된 시간만큼 대기
      }
    }
  }
  
  /**
   * API 오류 유형과 재시도 횟수에 따라 지수 백오프 대기 시간을 계산합니다.
   * @param {Error} apiError - 발생한 API 오류 객체
   * @param {number} attempt - 현재 재시도 횟수
   * @returns {number} 계산된 대기 시간 (ms)
   */
  static calculateBackoffTime(apiError, attempt) {
    // 오류 메시지에 'rate' 또는 '429'가 포함되면 Rate Limit 오류로 간주
    const isRateLimit = apiError.message.includes('rate') || apiError.message.includes('429');
    // 오류 메시지에 'timeout' 또는 'ECONNRESET'이 포함되면 타임아웃 오류로 간주
    const isTimeout = apiError.message.includes('timeout') || apiError.message.includes('ECONNRESET');
    
    let baseWaitTime;
    if (isRateLimit) {
      baseWaitTime = Math.pow(3, attempt) * 1000; // Rate Limit: 3^attempt * 1000ms
    } else if (isTimeout) {
      baseWaitTime = Math.pow(2, attempt) * 800; // Timeout: 2^attempt * 800ms
    } else {
      baseWaitTime = Math.pow(2, attempt) * 1000; // 기타 오류: 2^attempt * 1000ms
    }
    
    const jitter = Math.random() * 150; // 랜덤 지터 추가하여 동시에 많은 요청이 발생하는 것 방지
    return baseWaitTime + jitter;
  }
}

// === 임베딩 생성기 (캐싱 최적화) ===
// 임베딩 API 호출을 효율적으로 관리하고 캐싱을 통해 중복 호출을 줄이는 클래스.
class EmbeddingGenerator {
  /**
   * 문장들의 임베딩을 생성하며, 기존 캐시를 활용하여 API 호출을 최적화합니다.
   * @param {Array<string>} sentences - 임베딩을 생성할 문장 문자열 배열
   * @param {ConfigManager} config - 설정 관리자 인스턴스
   * @param {string} logPrefix - 로그 접두사
   * @param {Map} embeddingCache - 임베딩 캐시 Map 객체
   * @returns {Promise<Array<Array<number>>>} 각 문장의 임베딩 벡터 배열
   */
  static async generateCached(sentences, config, logPrefix, embeddingCache) {
    const uncachedSentences = []; // 캐시에 없는 문장들을 저장할 배열
    const sentenceIndices = []; // 원본 문장 배열에서의 인덱스를 저장할 배열
    const results = new Array(sentences.length); // 최종 결과를 저장할 배열
    
    // 캐시 확인: 각 문장이 이미 캐시에 있는지 확인하고, 있으면 결과에 추가
    sentences.forEach((sentence, index) => {
      // 캐시 키 생성: 문장 앞 80자와 전체 길이 조합 (충돌 가능성 낮춤)
      const cacheKey = sentence.substring(0, 80) + sentence.length;
      if (embeddingCache.has(cacheKey)) {
        results[index] = embeddingCache.get(cacheKey); // 캐시된 임베딩 사용
      } else {
        uncachedSentences.push(sentence); // 캐시에 없으면 새로 임베딩해야 할 문장 목록에 추가
        sentenceIndices.push(index); // 원본 인덱스 저장
      }
    });
    
    if (uncachedSentences.length > 0) {
      console.log(`${logPrefix} 📡 Generating embeddings for ${uncachedSentences.length} new sentences`);
      
      // 캐시에 없는 문장들에 대해 임베딩 API 호출
      const newEmbeddings = await this.generateEmbeddings(uncachedSentences, config, logPrefix);
      
      // 새로 생성된 임베딩을 결과 배열에 할당하고 캐시에 저장
      newEmbeddings.forEach((embedding, i) => {
        const originalIndex = sentenceIndices[i]; // 원본 문장의 인덱스
        results[originalIndex] = embedding; // 결과 배열에 임베딩 할당
        
        // 캐시 크기 제한 내에서 캐시에 저장
        if (embeddingCache.size < CHUNKING_CONSTANTS.CACHE_SIZE_LIMIT) {
          const cacheKey = uncachedSentences[i].substring(0, 80) + uncachedSentences[i].length;
          embeddingCache.set(cacheKey, embedding);
        }
      });
    }
    
    return results; // 모든 문장의 임베딩 반환 (캐시 + 새로 생성)
  }
  
  /**
   * 실제 임베딩 API를 호출하여 문장들의 임베딩을 생성합니다.
   * @param {Array<string>} sentences - 임베딩을 생성할 문장 문자열 배열
   * @param {ConfigManager} config - 설정 관리자 인스턴스
   * @param {string} logPrefix - 로그 접두사
   * @returns {Promise<Array<Array<number>>>} 각 문장의 임베딩 벡터 배열
   * @throws {Error} API 호출 실패 시
   */
  static async generateEmbeddings(sentences, config, logPrefix) {
    // 입력 크기 최적화: API 입력 길이 제한을 고려하여 문장 텍스트를 자름
    const limitedSentences = sentences.map(sentence => {
      if (sentence.length > CHUNKING_CONSTANTS.MAX_INPUT_LENGTH) {
        // MAX_INPUT_LENGTH를 초과하면 앞부분 80% + 뒷부분 20%만 사용하고 중간은 "..."으로 대체
        const start = sentence.substring(0, CHUNKING_CONSTANTS.MAX_INPUT_LENGTH * 0.8);
        const end = sentence.substring(sentence.length - CHUNKING_CONSTANTS.MAX_INPUT_LENGTH * 0.2);
        return start + '...' + end;
      }
      return sentence;
    });

    try {
      // Upstage 임베딩 API 호출
      const response = await context.http.post({
        url: config.upstageBaseUrl,
        headers: {
          Authorization: [`Bearer ${config.upstageApiKey}`],
          "Content-Type": ["application/json"],
          "Accept-Encoding": ["gzip, deflate, br"],
          "Connection": ["keep-alive"],
          "Cache-Control": ["no-cache"], // 캐싱 방지 헤더
          "User-Agent": ["MongoDB-Atlas-Compatible/1.0"]
        },
        body: JSON.stringify({
          model: config.embeddingModel,
          input: limitedSentences,
          encoding_format: "float",
          dimensions: 4096
        }),
        timeout: config.requestTimeout
      });

      const responseData = JSON.parse(response.body.text());
      
      if (!responseData.data || !Array.isArray(responseData.data)) {
        throw new Error(`Invalid API response structure`); // API 응답 구조 유효성 검사
      }

      return responseData.data.map(item => item.embedding); // 임베딩 벡터만 추출하여 반환
    } catch (error) {
      console.error(`${logPrefix} ❌ Embedding generation failed:`, error.message);
      throw error; // 오류 전파
    }
  }
}