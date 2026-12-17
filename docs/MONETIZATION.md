# 사초 AI — 수익화 활성화 가이드 (Option A · Freemium)

> ⚠ **2026-12-18 변경**: 개인 이용은 **무료**로 정했다 (결제 없음). 퀴즈는 AI 없이 사료 데이터로 만들어 무제한,
> AI 사관 대화는 1인당 5회 + 사이트 하루 1,000회 상한. 아래 월 ₩4,900 freemium 구조는 이전 안이며
> 코드(`core/monetization.py`, `FREEMIUM_ENABLED = False`)는 꺼져 있다.

> **현재 상태**: 🛑 **비활성** — 모든 사용자가 전체 기능 무료 이용 (공모전 시연 모드)
> **활성화 트리거**: 단 한 줄 — `core/monetization.py` 의 `FREEMIUM_ENABLED = True`

---

## 1. 요금제 정의

| 항목 | 🌱 무료 (₩0) | 💎 프리미엄 (₩4,900/월) |
|---|---|---|
| **코스** | 3개 (정동·북촌·경주) | 9개 전체 + 신규 추가분 |
| **자유 채팅** | 일 5회 | 무제한 |
| **컬렉션 보관** | 30개 | 132개 (전체) |
| **광고** | 도서·전시·상품 슬롯 노출 | 광고 X |
| **시즌 챌린지** | X | 한정 칭호 + 보상 |
| **다국어** | 4언어 모두 | 4언어 모두 |
| **랭킹** | 자체 브라우저 내 | 자체 브라우저 내 (+추후 글로벌) |

코스별 무료/유료 매핑 (core/quest.py COURSES dict `tier` 필드):

| 무료 (🌱) | 프리미엄 (💎) |
|---|---|
| jeongdong (정동) | jongno_palaces (4대궁) |
| bukchon_kpdh (북촌 KPDH) | jongno_kculture (K-콘텐츠) |
| gyeongju_5 (경주) | danyang_palgyeong (단양) |
| | gbg_inside (경복궁 안) |
| | dsg_inside (덕수궁 안) |
| | ghm_secrets (광화문 비사) |

---

## 2. 코드 구조 — 이미 깔린 것

### `core/monetization.py`
- `FREEMIUM_ENABLED` 마스터 토글 (현재 False)
- `PLAN_TIERS` 요금제 정의 dict
- `is_course_unlocked(cid, plan)` — 잠금 판정
- `chat_remaining_today(state, plan)` — 채팅 한도 잔량
- `can_chat(state, plan)`, `show_ads(plan)`, `collection_max(plan)`
- `record_chat(state)`, `record_llm_call(state, kind)` — 사용량 카운터
- `lock_reason(cid, plan, lang)`, `chat_blocked_reason(...)` — 4언어 잠금 멘트

### `core/persistence.py`
- 영속화 키에 추가: `user_plan`, `chat_total_calls`, `llm_total_calls`,
  `_chat_count_today`, `_chat_last_date`
- localStorage 에 자동 저장 → 프로파일별로 분리

### `app.py`
- 자유 채팅 시 `record_chat()` + `record_llm_call(state, "chat")` 호출
- 퀴즈 생성 시 `record_llm_call(state, "quiz_gen")` 호출
- 모두 동작에는 영향 없음 — 데이터만 수집

---

## 3. 활성화 절차 (공모전 후)

### A. 사전 준비
1. **Stripe 계정** 개설 → Test mode 에서 Product/Price 생성
   - Product: `사초 AI 프리미엄`
   - Price: ₩4,900/월 (KRW 정기 결제)
2. **환경 변수** 추가 (Streamlit Cloud Secrets):
   ```
   STRIPE_SECRET_KEY = sk_live_...
   STRIPE_WEBHOOK_SECRET = whsec_...
   STRIPE_PRICE_ID_PREMIUM_MONTHLY = price_...
   STRIPE_PUBLIC_KEY = pk_live_...
   ```
3. **Webhook endpoint** 셋업 — `customer.subscription.{created,updated,deleted}`
   를 받아 사용자 `user_plan` 갱신
4. **인증 시스템** — 현재 닉네임 기반에 이메일/OAuth 추가 필요 (Google 1-tap 권장)

### B. 코드 변경 (1줄)
```python
# core/monetization.py
FREEMIUM_ENABLED = True   # 🔓 활성화
```

### C. UI 추가 작업 (해야 할 일)
- [ ] 코스 카드에 `tier` 배지 노출 (🌱 무료 / 💎 프리미엄)
- [ ] 잠긴 코스 선택 시 `lock_reason()` + 업그레이드 CTA 표시
- [ ] 자유 채팅 입력창 위에 `chat_remaining_today()` 카운터 노출
- [ ] 채팅 한도 소진 시 `chat_blocked_reason()` + 업그레이드 CTA
- [ ] 톱바에 현재 요금제 chip (🌱/💎)
- [ ] 업그레이드 페이지 (Stripe Checkout 연동)
- [ ] 광고 슬롯 — 사료 카드 옆, 코스 완주 화면

### D. 마이그레이션
- 기존 무료 사용자 → 모두 `user_plan = "free"` 로 시작
- "오픈 기념 30일 무료 프리미엄" 같은 이벤트 트리거 (선택)

---

## 4. KPI 목표 (활성화 후 6개월)

| 지표 | 1개월 | 3개월 | 6개월 |
|---|---|---|---|
| DAU | 50 | 300 | 1,000 |
| 무료→프리미엄 전환율 | 1% | 3% | 5% |
| ARPU (월) | ₩100 | ₩200 | ₩300 |
| **월 매출** | ₩50K | ₩300K | ₩1.5M |
| LLM 비용 (Anthropic) | ₩100K | ₩400K | ₩1.2M |
| **운영 손익** | -₩50K | -₩100K | **+₩300K** |

손익분기 ≈ **6개월 차에 흑자 진입** (B2B 1곳만 추가되면 더 빨라짐)

---

## 5. B2B 라이선스 (병행 추천)

Option D 모델 — 도서관·학교·박물관·관광공사에 사이트 라이선스 판매.
공모전 수상 시 영업 레퍼런스 강력.

| 잠재 고객 | 패키지 | 연 라이선스 |
|---|---|---|
| 시·도 교육청 | 모든 중학교 한국사 보조 | ₩200~500만 |
| 국립박물관 | 관람객 사전학습 | ₩300~500만 |
| 지자체 관광과 | 코스 커스터마이즈 + 임베드 | ₩200~400만 |
| 출판사 (한국사 교재) | 본문 QR → 사초 AI | ₩100~300만 |

코드 변경 거의 없음 — 화이트라벨(로고/색 교체) 옵션만 추가하면 됨.

---

## 6. 활성화 체크리스트 (그날)

```
[ ] Stripe 계정 + 상품 등록 완료
[ ] Streamlit Cloud Secrets 4개 환경변수 등록
[ ] 이메일 인증 시스템 (Google OAuth or 매직링크)
[ ] Webhook handler 라우트 추가
[ ] UI 작업 (위 §3.C 7개 항목)
[ ] 사전 공지 (현 사용자에게 7일 전 이메일)
[ ] FREEMIUM_ENABLED = True ← 마지막 1줄
[ ] 첫 24시간 모니터링 (전환율, 결제 실패율, 이탈률)
```

---

## 7. 위험 신호 — 즉시 롤백 조건

- 무료 채팅 한도(5회/일) 소진 후 **이탈률 > 60%** → 한도 7~10회로 상향
- 프리미엄 결제 시도 **실패율 > 10%** → Stripe 설정 점검
- 무료 코스 3개 클리어 후 **유료 전환율 < 0.5%** → 무료 코스 4개로 확장
  또는 가격 인하 (₩3,900)

롤백: `FREEMIUM_ENABLED = False` → 1분 내 무료 모드 복귀, 결제된 사용자는
Stripe 환불 (서비스 신뢰 우선).
