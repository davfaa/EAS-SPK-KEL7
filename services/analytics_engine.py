import math

import numpy as np

from services.data_pipeline import DataPipeline


REACTOR_BENEFITS = [
    'technology_readiness',
    'safety_score',
    'waste_reduction',
    'fuel_efficiency',
    'grid_flexibility',
    'local_supply_chain',
    'public_acceptance',
]

REACTOR_COSTS = ['capital_cost_usd_kw', 'deployment_year', 'regulatory_complexity']


class AnalyticsEngine:
    """Analitik trend, forecasting, risiko, dan skenario energi."""

    @staticmethod
    def build_dashboard_payload(store_data):
        reactor_rows = DataPipeline.integrate_reactor_rows(store_data.get('reactor_data', []))
        energy_rows = sorted(store_data.get('energy_demand', []), key=lambda row: int(row.get('year', 0)))
        normalized_reactors = DataPipeline.normalize_rows(reactor_rows, REACTOR_BENEFITS, REACTOR_COSTS)
        trend = AnalyticsEngine.trend_analysis(energy_rows)
        forecast = AnalyticsEngine.forecast_energy_demand(energy_rows, 2040)
        risk = AnalyticsEngine.risk_assessment(normalized_reactors)
        scenarios = AnalyticsEngine.scenario_analysis(normalized_reactors, forecast)
        kpis = AnalyticsEngine.kpis(normalized_reactors, energy_rows, forecast, risk)

        return {
            'reactors': normalized_reactors,
            'energy_rows': energy_rows,
            'trend': trend,
            'forecast': forecast,
            'risk': risk,
            'scenarios': scenarios,
            'kpis': kpis,
            'sources': store_data.get('sources', []),
            'last_updated': store_data.get('last_updated'),
        }

    @staticmethod
    def trend_analysis(rows):
        if len(rows) < 2:
            return {'cagr': 0.0, 'slope': 0.0, 'direction': 'stabil', 'average_growth': 0.0}

        years = np.array([float(row['year']) for row in rows], dtype=float)
        demand = np.array([float(row['demand_twh']) for row in rows], dtype=float)
        slope, intercept = np.polyfit(years, demand, 1)
        growth_rates = []
        for previous, current in zip(demand[:-1], demand[1:]):
            if previous:
                growth_rates.append((current - previous) / previous)

        first, last = demand[0], demand[-1]
        periods = max(1, len(demand) - 1)
        cagr = ((last / first) ** (1 / periods) - 1) if first > 0 else 0
        average_growth = float(np.mean(growth_rates)) if growth_rates else 0.0
        return {
            'cagr': round(float(cagr), 4),
            'slope': round(float(slope), 3),
            'intercept': round(float(intercept), 3),
            'direction': 'naik' if slope > 0 else 'turun' if slope < 0 else 'stabil',
            'average_growth': round(average_growth, 4),
        }

    @staticmethod
    def forecast_energy_demand(rows, target_year=2040):
        if not rows:
            rows = [{'year': 2024, 'demand_twh': 306}]

        years = np.array([float(row['year']) for row in rows], dtype=float)
        demand = np.array([float(row['demand_twh']) for row in rows], dtype=float)
        if len(rows) == 1:
            slope, intercept = 12.0, demand[0] - (12.0 * years[0])
        else:
            slope, intercept = np.polyfit(years, demand, 1)

        forecast = []
        start_year = int(max(years)) + 1
        for year in range(start_year, target_year + 1):
            baseline = max(0.0, slope * year + intercept)
            forecast.append({
                'year': year,
                'baseline_twh': round(float(baseline), 2),
                'high_growth_twh': round(float(baseline * 1.12), 2),
                'efficiency_twh': round(float(baseline * 0.92), 2),
            })

        final = forecast[-1] if forecast else {
            'year': int(years[-1]),
            'baseline_twh': round(float(demand[-1]), 2),
            'high_growth_twh': round(float(demand[-1] * 1.12), 2),
            'efficiency_twh': round(float(demand[-1] * 0.92), 2),
        }
        nuclear_capacity_gw = round((final['baseline_twh'] * 0.16) / (0.9 * 8.76), 2)
        return {
            'series': forecast,
            'target_year': target_year,
            'target_demand_twh': final['baseline_twh'],
            'high_growth_twh': final['high_growth_twh'],
            'efficiency_twh': final['efficiency_twh'],
            'recommended_nuclear_capacity_gw': nuclear_capacity_gw,
        }

    @staticmethod
    def risk_assessment(reactors):
        risks = []
        for reactor in reactors:
            normalized = reactor.get('normalized', {})
            cost_risk = 1 - normalized.get('capital_cost_usd_kw', 0.5)
            schedule_risk = 1 - normalized.get('deployment_year', 0.5)
            regulatory_risk = 1 - normalized.get('regulatory_complexity', 0.5)
            supply_chain_risk = 1 - normalized.get('local_supply_chain', 0.5)
            acceptance_risk = 1 - normalized.get('public_acceptance', 0.5)
            safety_buffer = normalized.get('safety_score', 0.5)

            score = (
                cost_risk * 0.18
                + schedule_risk * 0.2
                + regulatory_risk * 0.22
                + supply_chain_risk * 0.18
                + acceptance_risk * 0.14
                + (1 - safety_buffer) * 0.08
            )
            risks.append({
                'reactor': reactor.get('reactor', 'N/A'),
                'risk_score': round(float(score), 4),
                'risk_level': AnalyticsEngine._risk_level(score),
                'drivers': AnalyticsEngine._risk_drivers({
                    'Biaya': cost_risk,
                    'Jadwal': schedule_risk,
                    'Regulasi': regulatory_risk,
                    'Rantai pasok': supply_chain_risk,
                    'Penerimaan publik': acceptance_risk,
                }),
            })
        return sorted(risks, key=lambda item: item['risk_score'])

    @staticmethod
    def scenario_analysis(reactors, forecast):
        weights = {
            'base': {'technology_readiness': 0.18, 'safety_score': 0.18, 'capital_cost_usd_kw': 0.14, 'fuel_efficiency': 0.14, 'grid_flexibility': 0.12, 'local_supply_chain': 0.12, 'public_acceptance': 0.12},
            'accelerated': {'technology_readiness': 0.24, 'deployment_year': 0.2, 'capital_cost_usd_kw': 0.14, 'grid_flexibility': 0.16, 'safety_score': 0.16, 'local_supply_chain': 0.1},
            'safety_first': {'safety_score': 0.3, 'regulatory_complexity': 0.18, 'waste_reduction': 0.16, 'public_acceptance': 0.14, 'technology_readiness': 0.12, 'fuel_efficiency': 0.1},
            'industrialization': {'local_supply_chain': 0.24, 'capital_cost_usd_kw': 0.18, 'technology_readiness': 0.16, 'fuel_efficiency': 0.14, 'grid_flexibility': 0.14, 'public_acceptance': 0.14},
        }
        scenarios = {}
        for scenario, scenario_weights in weights.items():
            ranked = []
            for reactor in reactors:
                score = 0.0
                for column, weight in scenario_weights.items():
                    score += reactor.get('normalized', {}).get(column, 0.5) * weight
                ranked.append({'reactor': reactor.get('reactor', 'N/A'), 'score': round(score, 4)})
            ranked.sort(key=lambda item: item['score'], reverse=True)
            for index, item in enumerate(ranked, start=1):
                item['rank'] = index
            scenarios[scenario] = {
                'label': AnalyticsEngine._scenario_label(scenario),
                'ranking': ranked,
                'policy_focus': AnalyticsEngine._policy_focus(scenario, forecast),
            }
        return scenarios

    @staticmethod
    def kpis(reactors, energy_rows, forecast, risks):
        latest_demand = energy_rows[-1]['demand_twh'] if energy_rows else 0
        best_risk = risks[0] if risks else {'reactor': 'N/A', 'risk_score': 0}
        readiness = [row.get('technology_readiness') for row in reactors if row.get('technology_readiness') is not None]
        return {
            'reactor_count': len(reactors),
            'demand_row_count': len(energy_rows),
            'latest_demand_twh': latest_demand,
            'forecast_2040_twh': forecast['target_demand_twh'],
            'nuclear_capacity_gw': forecast['recommended_nuclear_capacity_gw'],
            'average_readiness': round(float(np.mean(readiness)), 2) if readiness else 0,
            'lowest_risk_reactor': best_risk['reactor'],
            'lowest_risk_score': best_risk['risk_score'],
        }

    @staticmethod
    def _risk_level(score):
        if score < 0.34:
            return 'Rendah'
        if score < 0.67:
            return 'Sedang'
        return 'Tinggi'

    @staticmethod
    def _risk_drivers(drivers):
        return [name for name, _ in sorted(drivers.items(), key=lambda item: item[1], reverse=True)[:3]]

    @staticmethod
    def _scenario_label(scenario):
        labels = {
            'base': 'Baseline Kebijakan',
            'accelerated': 'Akselerasi Net Zero',
            'safety_first': 'Keselamatan & Regulasi',
            'industrialization': 'Industrialisasi Nasional',
        }
        return labels.get(scenario, scenario.title())

    @staticmethod
    def _policy_focus(scenario, forecast):
        capacity = forecast['recommended_nuclear_capacity_gw']
        focus = {
            'base': f'Siapkan peta jalan nuklir {capacity} GW sampai 2040 dengan prioritas proyek percontohan.',
            'accelerated': 'Percepat regulasi tapak, perizinan, dan kemitraan teknologi untuk mengejar kebutuhan listrik tinggi.',
            'safety_first': 'Utamakan licensing, budaya keselamatan, dan komunikasi publik sebelum konstruksi skala besar.',
            'industrialization': 'Bangun rantai pasok komponen, SDM operator, dan skema pembiayaan industri nasional.',
        }
        return focus.get(scenario, 'Gunakan sebagai pembanding kebijakan.')
