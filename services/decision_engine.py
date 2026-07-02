import numpy as np

from methods import CPI, PROMETHEE, YagerMethod
from models.dddm import ReactorInsight
from services.analytics_engine import REACTOR_BENEFITS, REACTOR_COSTS


class DataDrivenDecisionEngine:
    """Integrasi data analitik ke CPI, PROMETHEE II, dan Yager KMKK."""

    CRITERIA = [
        ('technology_readiness', 'Kesiapan Teknologi', True, 0.16),
        ('safety_score', 'Keselamatan', True, 0.18),
        ('capital_cost_usd_kw', 'Biaya Investasi', False, 0.13),
        ('waste_reduction', 'Reduksi Limbah', True, 0.11),
        ('fuel_efficiency', 'Efisiensi Bahan Bakar', True, 0.11),
        ('grid_flexibility', 'Fleksibilitas Grid', True, 0.09),
        ('deployment_year', 'Kecepatan Deployment', False, 0.08),
        ('local_supply_chain', 'Rantai Pasok Lokal', True, 0.08),
        ('regulatory_complexity', 'Kompleksitas Regulasi', False, 0.04),
        ('public_acceptance', 'Penerimaan Publik', True, 0.02),
    ]

    @classmethod
    def calculate(cls, reactors, risks):
        alternatives = [row.get('reactor', 'N/A') for row in reactors]
        matrix = cls._decision_matrix(reactors)
        weights = np.array([item[3] for item in cls.CRITERIA], dtype=float)
        weights = weights / np.sum(weights)
        benefit_flags = [item[2] for item in cls.CRITERIA]

        if matrix.size == 0:
            return cls._empty_result()

        cpi_report = CPI.calculate_full_cpi_report(weights, matrix)
        cpi_scores = cpi_report['average']

        promethee = PROMETHEE(matrix, benefit_flags)
        promethee_params = cls._promethee_params(matrix)
        promethee_result = promethee.calculate(weights, promethee_params)
        promethee_scores = cls._normalize_vector(promethee_result['phi_net'])

        yager_result = cls._run_yager(reactors)
        yager_scores = np.array([
            yager_result['group_results'].get(name, 4) / 7 for name in alternatives
        ], dtype=float)

        hybrid_scores = (0.4 * cpi_scores) + (0.4 * promethee_scores) + (0.2 * yager_scores)
        risk_lookup = {item['reactor']: item for item in risks}

        ranking = []
        for index, name in enumerate(alternatives):
            risk = risk_lookup.get(name, {'risk_level': 'Sedang', 'risk_score': 0.5})
            ranking.append({
                'reactor': name,
                'cpi_score': round(float(cpi_scores[index]), 4),
                'promethee_score': round(float(promethee_result['phi_net'][index]), 4),
                'yager_score': round(float(yager_scores[index]), 4),
                'hybrid_score': round(float(hybrid_scores[index]), 4),
                'risk_level': risk['risk_level'],
                'risk_score': risk['risk_score'],
            })

        ranking.sort(key=lambda item: item['hybrid_score'], reverse=True)
        for rank, item in enumerate(ranking, start=1):
            item['rank'] = rank
            item['recommendation'] = cls._recommendation(item)

        return {
            'criteria': cls.CRITERIA,
            'alternatives': alternatives,
            'matrix': matrix.tolist(),
            'ranking': ranking,
            'cpi': {
                'average': [round(float(value), 4) for value in cpi_scores],
                'weighted_sum': [round(float(value), 4) for value in cpi_report['weighted_sum']],
                'geometric_mean': [round(float(value), 4) for value in cpi_report['geometric_mean']],
                'root_mean_square': [round(float(value), 4) for value in cpi_report['root_mean_square']],
            },
            'promethee': {
                'phi_plus': [round(float(value), 4) for value in promethee_result['phi_plus']],
                'phi_minus': [round(float(value), 4) for value in promethee_result['phi_minus']],
                'phi_net': [round(float(value), 4) for value in promethee_result['phi_net']],
            },
            'yager': yager_result,
            'insights': [
                ReactorInsight(
                    name=item['reactor'],
                    score=item['hybrid_score'],
                    rank=item['rank'],
                    risk_level=item['risk_level'],
                    risk_score=item['risk_score'],
                    recommendation=item['recommendation'],
                ).__dict__
                for item in ranking
            ],
        }

    @classmethod
    def sync_project(cls, db, project, Criterion, Alternative, DirectValue, CriterionType, PrometheeParameter, reactors):
        existing_criteria = {criterion.name: criterion for criterion in project.criteria}
        existing_alternatives = {alternative.name: alternative for alternative in project.alternatives}

        criteria = []
        for key, label, is_benefit, weight in cls.CRITERIA:
            criterion = existing_criteria.get(label)
            if criterion is None:
                criterion = Criterion(name=label, project_id=project.id, source='dddm')
                db.session.add(criterion)
                db.session.flush()
            criteria.append((key, criterion, is_benefit, weight))

            criterion_type = CriterionType.query.filter_by(criterion_id=criterion.id).first()
            if criterion_type is None:
                criterion_type = CriterionType(
                    criterion_id=criterion.id,
                    is_benefit=is_benefit,
                    weight_saw=weight,
                    weight_promethee=weight,
                )
                db.session.add(criterion_type)
            else:
                criterion_type.is_benefit = is_benefit
                criterion_type.weight_saw = weight
                criterion_type.weight_promethee = weight

            prom_param = PrometheeParameter.query.filter_by(criterion_id=criterion.id).first()
            if prom_param is None:
                db.session.add(PrometheeParameter(criterion_id=criterion.id, p_threshold=0.35, q_threshold=0.05))

        for reactor in reactors:
            name = reactor.get('reactor')
            if not name:
                continue
            alternative = existing_alternatives.get(name)
            if alternative is None:
                alternative = Alternative(name=name, project_id=project.id, source='dddm')
                db.session.add(alternative)
                db.session.flush()

            for key, criterion, _, _ in criteria:
                value = reactor.get(key)
                if value is None:
                    continue
                direct_value = DirectValue.query.filter_by(
                    project_id=project.id,
                    alternative_id=alternative.id,
                    criterion_id=criterion.id,
                ).first()
                if direct_value is None:
                    db.session.add(DirectValue(
                        project_id=project.id,
                        alternative_id=alternative.id,
                        criterion_id=criterion.id,
                        value=float(value),
                    ))
                else:
                    direct_value.value = float(value)

        db.session.commit()

    @classmethod
    def _decision_matrix(cls, reactors):
        rows = []
        for reactor in reactors:
            rows.append([
                float(reactor.get(key, 0) if reactor.get(key) is not None else 0)
                for key, _, _, _ in cls.CRITERIA
            ])
        return np.array(rows, dtype=float)

    @staticmethod
    def _promethee_params(matrix):
        params = []
        for column_index in range(matrix.shape[1]):
            column = matrix[:, column_index]
            spread = float(np.max(column) - np.min(column))
            p = max(spread * 0.45, 0.1)
            q = max(spread * 0.12, 0.01)
            params.append((p, min(q, p)))
        return params

    @classmethod
    def _run_yager(cls, reactors):
        criteria_weights = {}
        for key, label, _, weight in cls.CRITERIA:
            criteria_weights[label] = int(np.clip(round(1 + weight * 6 / 0.18), 1, 7))

        experts = {'PK1': {}, 'PK2': {}, 'PK3': {}}
        for reactor in reactors:
            name = reactor.get('reactor', 'N/A')
            normalized = reactor.get('normalized', {})
            for expert_index, expert in enumerate(experts, start=1):
                experts[expert][name] = {}
                for key, label, _, _ in cls.CRITERIA:
                    base = normalized.get(key, 0.5)
                    adjustment = (expert_index - 2) * 0.08
                    rating = int(np.clip(round(1 + (base + adjustment) * 6), 1, 7))
                    experts[expert][name][label] = rating

        return YagerMethod.run_analysis_with_data(criteria_weights, experts)

    @staticmethod
    def _normalize_vector(values):
        values = np.asarray(values, dtype=float)
        if values.size == 0:
            return values
        low, high = np.min(values), np.max(values)
        if high == low:
            return np.ones_like(values) * 0.5
        return (values - low) / (high - low)

    @staticmethod
    def _recommendation(item):
        if item['rank'] == 1 and item['risk_level'] != 'Tinggi':
            return 'Prioritas utama untuk studi kelayakan dan pilot project.'
        if item['risk_level'] == 'Tinggi':
            return 'Perlu mitigasi regulasi, pembiayaan, dan penerimaan publik sebelum dipilih.'
        if item['hybrid_score'] >= 0.6:
            return 'Layak sebagai kandidat pembanding dalam portofolio teknologi.'
        return 'Dipantau sebagai opsi jangka panjang sambil menunggu maturitas teknologi.'

    @staticmethod
    def _empty_result():
        return {
            'criteria': [],
            'alternatives': [],
            'matrix': [],
            'ranking': [],
            'cpi': {},
            'promethee': {},
            'yager': {},
            'insights': [],
        }
