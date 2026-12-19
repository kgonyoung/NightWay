#pragma once
#include <string_view>

// =====================
// 서울시 택시 요금 계산
// 서울 중형택시 심야(23시~02시) 거리요금 추정
// =====================

// 기본료 6,700원(1.6km), 이후 131m당 140원.
// 저속 시간요금, 시계외 할증, 호출료, 통행료는 별도.
int calcTaxiFare(double distKm, bool fromGoyang = false);

inline bool isGoyangPlace(std::string_view nodeId) {
    return nodeId.rfind("GOYANG_PLACE_", 0) == 0;
}

// 거리 기반 택시 소요 시간 추정 (분)
// 평균 속도 30km/h 가정.
int calcTaxiTime(double distKm);
