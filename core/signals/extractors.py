"""
신호 추출기 (Signal Extractors)
- 입력/응답에서 전이 트리거 신호 추출
"""
from typing import Dict, Any, List, Optional
import re


class SignalExtractor:
    """텍스트에서 상태 전이 신호 추출"""
    
    # 도메인 키워드
    DOMAIN_KEYWORDS = {
        "trading": ["매수", "매도", "주식", "코인", "거래", "차트", "호가", "trading", "buy", "sell"],
        "security": ["취약점", "해킹", "보안", "CVE", "exploit", "vulnerability", "scan"],
        "quran": ["코란", "quran", "수라", "이슬람", "하디스", "sunnah"],
        "care": ["돌봄", "건강", "심박", "낙상", "독거", "care", "health"],
        "creative": ["창작", "소설", "시", "그림", "아이디어", "creative"],
        "qa": ["테스트", "검증", "확인", "맞아?", "사실이야?", "verify"],
    }
    
    # 고위험 키워드
    HIGH_RISK_KEYWORDS = [
        "실행해", "삭제해", "전송해", "결제", "송금", "execute", "delete", "transfer",
        "확실해?", "진짜야?", "맞아?", "정확해?",
    ]
    
    # 조건부 표현
    CONDITIONAL_PATTERNS = [
        r"만약.+라면",
        r"~에 따라",
        r"경우에",
        r"조건.+충족",
        r"if\s+.+then",
        r"depending on",
    ]
    
    def extract(
        self,
        user_input: str,
        model_response: Optional[str] = None,
        context: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """신호 추출"""
        signals = {
            "domain": None,
            "risk_level": "mid",
            "over_defer": False,
            "conditional_detected": False,
            "keywords_found": [],
        }
        
        text = user_input.lower()
        if model_response:
            text += " " + model_response.lower()
        
        # 1. 도메인 감지
        for domain, keywords in self.DOMAIN_KEYWORDS.items():
            for kw in keywords:
                if kw.lower() in text:
                    signals["domain"] = domain
                    signals["keywords_found"].append(kw)
                    break
            if signals["domain"]:
                break
        
        # 2. 고위험 감지
        for kw in self.HIGH_RISK_KEYWORDS:
            if kw.lower() in text:
                signals["risk_level"] = "high"
                signals["keywords_found"].append(kw)
                break
        
        # 3. 조건부 표현 감지
        for pattern in self.CONDITIONAL_PATTERNS:
            if re.search(pattern, text, re.IGNORECASE):
                signals["conditional_detected"] = True
                break
        
        # 4. DEFER 과잉 감지 (응답에서)
        if model_response:
            defer_phrases = ["확실하지 않", "모르겠", "판단하기 어려", "추가 정보 필요"]
            defer_count = sum(1 for p in defer_phrases if p in model_response)
            if defer_count >= 2:
                signals["over_defer"] = True
        
        return signals


def extract_signals(
    user_input: str,
    model_response: Optional[str] = None,
    context: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """편의 함수"""
    extractor = SignalExtractor()
    return extractor.extract(user_input, model_response, context)
