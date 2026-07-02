from flask import Flask, render_template, request, redirect, url_for, session, jsonify
from flask_sqlalchemy import SQLAlchemy
import numpy as np
from scipy.linalg import eig
import os
from sqlalchemy import inspect, text
from werkzeug.exceptions import HTTPException
from methods import MPE, BayesMethod, CPI, SAW, PROMETHEE, YagerMethod, extract_alternative_values_from_comparisons, extract_alternative_values
from routes.dddm_routes import register_dddm_routes

app = Flask(__name__)
app.config['SQLALCHEMY_DATABASE_URI'] = os.environ.get('DATABASE_URL', 'sqlite:///ahp.db')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.secret_key = os.environ.get('SECRET_KEY', 'dev-secret-key')
db = SQLAlchemy(app)

# Models
class Project(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    creator_name = db.Column(db.String(100), nullable=False, default='Tidak diketahui')
    criteria = db.relationship('Criterion', backref='project', lazy=True, cascade="all, delete-orphan", order_by='Criterion.id')
    alternatives = db.relationship('Alternative', backref='project', lazy=True, cascade="all, delete-orphan", order_by='Alternative.id')

class Criterion(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    project_id = db.Column(db.Integer, db.ForeignKey('project.id'), nullable=False)
    source = db.Column(db.String(20), nullable=False, default='manual')
    comparisons = db.relationship('Comparison', backref='criterion', lazy=True, cascade="all, delete-orphan")

class Alternative(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    project_id = db.Column(db.Integer, db.ForeignKey('project.id'), nullable=False)
    source = db.Column(db.String(20), nullable=False, default='manual')

class Comparison(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    criterion_id = db.Column(db.Integer, db.ForeignKey('criterion.id'), nullable=False)
    item1_id = db.Column(db.Integer, nullable=False)  # Could be criterion or alternative
    item2_id = db.Column(db.Integer, nullable=False)
    value = db.Column(db.Float, nullable=False)  # 1/9 to 9
    type = db.Column(db.String(10), nullable=False)  # 'criteria' or 'alternatives'


# ==================== MODELS UNTUK SAW & PROMETHEE ====================

class CriterionType(db.Model):
    """Model untuk menyimpan tipe kriteria (Benefit/Cost) dan bobot untuk SAW/PROMETHEE"""
    id = db.Column(db.Integer, primary_key=True)
    criterion_id = db.Column(db.Integer, db.ForeignKey('criterion.id', ondelete='CASCADE'), nullable=False, unique=True)
    criterion = db.relationship('Criterion', backref=db.backref('type_info', uselist=False, cascade='all, delete-orphan'))
    is_benefit = db.Column(db.Boolean, default=True)  # True = Benefit (Max), False = Cost (Min)
    weight_saw = db.Column(db.Float, default=1.0)  # Bobot untuk SAW (default 1.0)
    weight_promethee = db.Column(db.Float, default=1.0)  # Bobot untuk PROMETHEE
    
    def __repr__(self):
        return f"<CriterionType {self.criterion.name}>"


class PrometheeParameter(db.Model):
    """Model untuk menyimpan parameter PROMETHEE (p, q) per kriteria"""
    id = db.Column(db.Integer, primary_key=True)
    criterion_id = db.Column(db.Integer, db.ForeignKey('criterion.id', ondelete='CASCADE'), nullable=False, unique=True)
    criterion = db.relationship('Criterion', backref=db.backref('promethee_param', uselist=False, cascade='all, delete-orphan'))
    p_threshold = db.Column(db.Float, default=0.5)  # Preference threshold
    q_threshold = db.Column(db.Float, default=0.1)  # Indifference threshold
    
    def __repr__(self):
        return f"<PrometheeParameter C{self.criterion_id} p={self.p_threshold}>"


class YagerCriterionWeight(db.Model):
    """Bobot kriteria tersimpan untuk metode Yager KMKK."""
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey('project.id', ondelete='CASCADE'), nullable=False)
    criterion_id = db.Column(db.Integer, db.ForeignKey('criterion.id', ondelete='CASCADE'), nullable=False)
    weight = db.Column(db.Integer, default=4)


class YagerRating(db.Model):
    """Penilaian pakar tersimpan untuk metode Yager KMKK."""
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey('project.id', ondelete='CASCADE'), nullable=False)
    expert_name = db.Column(db.String(20), nullable=False)
    alternative_id = db.Column(db.Integer, db.ForeignKey('alternative.id', ondelete='CASCADE'), nullable=False)
    criterion_id = db.Column(db.Integer, db.ForeignKey('criterion.id', ondelete='CASCADE'), nullable=False)
    rating = db.Column(db.Integer, default=4)


class DirectValue(db.Model):
    """Model untuk menyimpan nilai alternatif langsung (bukan perbandingan pairwise)"""
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey('project.id', ondelete='CASCADE'), nullable=False)
    alternative_id = db.Column(db.Integer, db.ForeignKey('alternative.id', ondelete='CASCADE'), nullable=False)
    criterion_id = db.Column(db.Integer, db.ForeignKey('criterion.id', ondelete='CASCADE'), nullable=False)
    value = db.Column(db.Float, nullable=False)  # Nilai langsung (benefit/cost score)
    
    __table_args__ = (db.UniqueConstraint('project_id', 'alternative_id', 'criterion_id', name='unique_direct_value'),)
    
    def __repr__(self):
        return f"<DirectValue A{self.alternative_id}-C{self.criterion_id}={self.value}>"


def clamp_number(value, default, min_value=None, max_value=None, cast=float):
    try:
        parsed = cast(value)
    except (TypeError, ValueError):
        parsed = default

    if min_value is not None:
        parsed = max(min_value, parsed)
    if max_value is not None:
        parsed = min(max_value, parsed)
    return parsed

# AHP Functions
def calculate_weights(matrix):
    matrix = np.asarray(matrix, dtype=float)
    if matrix.size == 0:
        return np.array([]), 0.0

    eigenvalues, eigenvectors = eig(matrix)
    max_index = np.argmax(np.real(eigenvalues))
    max_eigenvalue = float(np.real(eigenvalues[max_index]))
    weights = np.abs(np.real(eigenvectors[:, max_index]))
    weight_sum = np.sum(weights)

    if weight_sum <= 0 or np.isnan(weight_sum):
        weights = np.ones(matrix.shape[0]) / matrix.shape[0]
    else:
        weights = weights / weight_sum

    return weights, max_eigenvalue

def consistency_index(lambda_max, n):
    RI = {1: 0, 2: 0, 3: 0.58, 4: 0.9, 5: 1.12, 6: 1.24, 7: 1.32, 8: 1.41, 9: 1.45}
    if n <= 2:
        return 0.0
    if n - 1 == 0 or RI.get(n, 1.49) == 0:
        return 0.0
    return (lambda_max - n) / (n - 1) / RI.get(n, 1.49)


HYBRID_STAGE1_LABELS = {
    'mpe': 'MPE',
    'bayes': 'Bayes',
    'cpi': 'CPI'
}

HYBRID_STAGE2_LABELS = {
    'ahp': 'AHP',
    'saw': 'SAW',
    'promethee': 'PROMETHEE II'
}

HYBRID_STAGE3_LABELS = {
    'yager': 'Yager KMKK'
}


def build_criteria_matrix(criteria):
    n_crit = len(criteria)
    criterion_ids = [crit.id for crit in criteria]
    crit_matrix = np.ones((n_crit, n_crit))

    for comp in Comparison.query.filter(
        Comparison.type == 'criteria',
        Comparison.criterion_id.in_(criterion_ids)
    ).all():
        if comp.item1_id < n_crit and comp.item2_id < n_crit:
            crit_matrix[comp.item1_id, comp.item2_id] = comp.value
            crit_matrix[comp.item2_id, comp.item1_id] = 1 / comp.value

    return crit_matrix


def get_existing_comparison_values(comparisons, n):
    allowed_values = [
        1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0,
        1.0 / 2.0, 1.0 / 3.0, 1.0 / 4.0, 1.0 / 5.0,
        1.0 / 6.0, 1.0 / 7.0, 1.0 / 8.0, 1.0 / 9.0
    ]
    allowed_labels = {
        1.0: '1',
        2.0: '2',
        3.0: '3',
        4.0: '4',
        5.0: '5',
        6.0: '6',
        7.0: '7',
        8.0: '8',
        9.0: '9',
        1.0 / 2.0: '0.5',
        1.0 / 3.0: '0.3333333333',
        1.0 / 4.0: '0.25',
        1.0 / 5.0: '0.2',
        1.0 / 6.0: '0.1666666667',
        1.0 / 7.0: '0.1428571429',
        1.0 / 8.0: '0.125',
        1.0 / 9.0: '0.1111111111'
    }
    values = {}
    for comp in comparisons:
        if 0 <= comp.item1_id < n and 0 <= comp.item2_id < n and comp.item1_id < comp.item2_id:
            nearest = min(allowed_values, key=lambda option: abs(option - comp.value))
            values[f'{comp.item1_id}_{comp.item2_id}'] = allowed_labels[nearest]
    return values


def clear_criteria_comparisons(criteria):
    criterion_ids = [crit.id for crit in criteria]
    if criterion_ids:
        Comparison.query.filter(
            Comparison.type == 'criteria',
            Comparison.criterion_id.in_(criterion_ids)
        ).delete(synchronize_session=False)


def clear_alternative_comparisons(criterion_id):
    Comparison.query.filter_by(
        criterion_id=criterion_id,
        type='alternatives'
    ).delete(synchronize_session=False)


def load_saved_yager_data(project_id):
    weights = {}
    for row in YagerCriterionWeight.query.filter_by(project_id=project_id).all():
        weights[str(row.criterion_id)] = int(row.weight)

    ratings = {}
    rows = YagerRating.query.filter_by(project_id=project_id).all()
    for row in rows:
        ratings.setdefault(row.expert_name, {})
        ratings[row.expert_name].setdefault(str(row.alternative_id), {})
        ratings[row.expert_name][str(row.alternative_id)][str(row.criterion_id)] = int(row.rating)

    expert_numbers = []
    for row in rows:
        if row.expert_name.startswith('PK') and row.expert_name[2:].isdigit():
            expert_numbers.append(int(row.expert_name[2:]))

    return {
        'criteria_weights': weights,
        'expert_ratings': ratings,
        'num_experts': max(expert_numbers, default=3),
        'project_id': project_id
    }


def save_yager_data(project_id, criteria, alternatives, form):
    num_experts = clamp_number(form.get('num_experts'), 3, 2, 10, int)

    YagerCriterionWeight.query.filter_by(project_id=project_id).delete(synchronize_session=False)
    YagerRating.query.filter_by(project_id=project_id).delete(synchronize_session=False)

    criteria_weights = {}
    for crit in criteria:
        weight = clamp_number(form.get(f'weight_{crit.id}'), 4, 1, 7, int)
        criteria_weights[str(crit.id)] = weight
        db.session.add(YagerCriterionWeight(project_id=project_id, criterion_id=crit.id, weight=weight))

    expert_ratings = {}
    for i in range(1, num_experts + 1):
        expert_name = f'PK{i}'
        expert_ratings[expert_name] = {}
        for alt in alternatives:
            expert_ratings[expert_name][str(alt.id)] = {}
            for crit in criteria:
                rating = clamp_number(form.get(f'rating_PK{i}_{alt.id}_{crit.id}'), 4, 1, 7, int)
                expert_ratings[expert_name][str(alt.id)][str(crit.id)] = rating
                db.session.add(YagerRating(
                    project_id=project_id,
                    expert_name=expert_name,
                    alternative_id=alt.id,
                    criterion_id=crit.id,
                    rating=rating
                ))

    db.session.commit()

    return {
        'criteria_weights': criteria_weights,
        'expert_ratings': expert_ratings,
        'num_experts': num_experts,
        'project_id': project_id
    }


def get_project_analysis_data(project):
    criteria = project.criteria
    alternatives = project.alternatives

    if len(criteria) == 0 or len(alternatives) == 0:
        return None

    crit_matrix = build_criteria_matrix(criteria)
    crit_weights, lambda_crit = calculate_weights(crit_matrix)
    alt_values = extract_alternative_values(project, criteria, Comparison, DirectValue)

    return {
        'criteria': criteria,
        'alternatives': alternatives,
        'crit_matrix': crit_matrix,
        'crit_weights': crit_weights,
        'lambda_crit': lambda_crit,
        'ci_crit': consistency_index(lambda_crit, len(criteria)),
        'alt_values': alt_values
    }


def get_stage_one_scores(stage1_method, crit_weights, alt_values):
    if stage1_method == 'mpe':
        scores = MPE.calculate_scores(crit_weights, alt_values)
        score_label = 'Skor MPE'
    elif stage1_method == 'bayes':
        bayes_result = BayesMethod.calculate_expected_values(crit_weights, alt_values)
        scores = bayes_result['expected_values']
        score_label = 'Expected Value Bayes'
    elif stage1_method == 'cpi':
        cpi_report = CPI.calculate_full_cpi_report(crit_weights, alt_values)
        scores = cpi_report['average']
        score_label = 'Skor CPI Rata-rata'
    else:
        raise ValueError('Metode tahap 1 tidak valid')

    return np.asarray(scores, dtype=float), score_label


def format_ranked_scores(alternatives, scores, score_key='score'):
    ranked = []
    for i, alt in enumerate(alternatives):
        ranked.append({
            'id': alt.id,
            'name': alt.name,
            score_key: float(scores[i]),
            'rank': i + 1
        })

    ranked.sort(key=lambda item: item[score_key], reverse=True)
    for rank, item in enumerate(ranked, start=1):
        item['rank'] = rank
    return ranked


def get_saw_configs(criteria):
    configs = []
    created = False

    for crit in criteria:
        crit_type = CriterionType.query.filter_by(criterion_id=crit.id).first()
        if not crit_type:
            crit_type = CriterionType(criterion_id=crit.id, is_benefit=True, weight_saw=1.0)
            db.session.add(crit_type)
            created = True

        configs.append({
            'criterion': crit,
            'is_benefit': crit_type.is_benefit,
            'weight': crit_type.weight_saw
        })

    if created:
        db.session.commit()

    return configs


def get_promethee_configs(criteria):
    criterion_configs = []
    promethee_params = []
    created = False

    for crit in criteria:
        crit_type = CriterionType.query.filter_by(criterion_id=crit.id).first()
        if not crit_type:
            crit_type = CriterionType(criterion_id=crit.id, is_benefit=True, weight_promethee=1.0)
            db.session.add(crit_type)
            created = True

        prom_param = PrometheeParameter.query.filter_by(criterion_id=crit.id).first()
        if not prom_param:
            prom_param = PrometheeParameter(criterion_id=crit.id, p_threshold=0.5, q_threshold=0.1)
            db.session.add(prom_param)
            created = True

        criterion_configs.append({
            'criterion': crit,
            'is_benefit': crit_type.is_benefit,
            'weight': crit_type.weight_promethee
        })
        promethee_params.append({
            'criterion_id': crit.id,
            'p': prom_param.p_threshold,
            'q': prom_param.q_threshold
        })

    if created:
        db.session.commit()

    return criterion_configs, promethee_params


def calculate_ahp_for_selected_alternatives(criteria, alternatives, selected_indices):
    selected_alternatives = [alternatives[idx] for idx in selected_indices]
    n_crit = len(criteria)
    n_alt = len(selected_indices)

    crit_matrix = build_criteria_matrix(criteria)
    crit_weights, lambda_crit = calculate_weights(crit_matrix)
    ci_crit = consistency_index(lambda_crit, n_crit)

    local_index_map = {original_idx: local_idx for local_idx, original_idx in enumerate(selected_indices)}
    alt_weights = []

    for crit in criteria:
        alt_matrix = np.ones((n_alt, n_alt))
        comparisons = Comparison.query.filter_by(criterion_id=crit.id, type='alternatives').all()

        for comp in comparisons:
            if comp.item1_id in local_index_map and comp.item2_id in local_index_map:
                local_i = local_index_map[comp.item1_id]
                local_j = local_index_map[comp.item2_id]
                alt_matrix[local_i, local_j] = comp.value
                alt_matrix[local_j, local_i] = 1 / comp.value

        weights, _ = calculate_weights(alt_matrix)
        alt_weights.append(weights)

    alt_weights = np.array(alt_weights).T
    overall_scores = alt_weights @ crit_weights
    results = format_ranked_scores(selected_alternatives, overall_scores)

    return {
        'results': results,
        'score_label': 'Skor AHP',
        'details': {
            'ci_crit': ci_crit
        }
    }


def calculate_stage_two_results(stage2_method, criteria, alternatives, selected_indices, alt_values):
    selected_alternatives = [alternatives[idx] for idx in selected_indices]
    selected_matrix = alt_values[selected_indices, :]

    if stage2_method == 'ahp':
        return calculate_ahp_for_selected_alternatives(criteria, alternatives, selected_indices)

    if stage2_method == 'saw':
        criterion_configs = get_saw_configs(criteria)
        saw_engine = SAW(selected_matrix, [cfg['is_benefit'] for cfg in criterion_configs])
        saw_result = saw_engine.calculate(np.array([cfg['weight'] for cfg in criterion_configs]))
        results = format_ranked_scores(selected_alternatives, saw_result['final_scores'])
        return {
            'results': results,
            'score_label': 'Skor SAW',
            'details': {
                'criterion_configs': criterion_configs
            }
        }

    if stage2_method == 'promethee':
        criterion_configs, promethee_params = get_promethee_configs(criteria)
        prom_engine = PROMETHEE(selected_matrix, [cfg['is_benefit'] for cfg in criterion_configs])
        prom_result = prom_engine.calculate(
            np.array([cfg['weight'] for cfg in criterion_configs]),
            [(param['p'], param['q']) for param in promethee_params]
        )

        results = []
        for i, alt in enumerate(selected_alternatives):
            results.append({
                'id': alt.id,
                'name': alt.name,
                'score': float(prom_result['phi_net'][i]),
                'rank': int(prom_result['rankings'][i]),
                'phi_plus': float(prom_result['phi_plus'][i]),
                'phi_minus': float(prom_result['phi_minus'][i])
            })
        results.sort(key=lambda item: item['rank'])

        return {
            'results': results,
            'score_label': 'Net Flow PROMETHEE',
            'details': {
                'criterion_configs': criterion_configs,
                'promethee_params': promethee_params
            }
        }

    if stage2_method == 'yager':
        # Jika stage2 dipanggil langsung sebagai Yager, biarkan fungsi lama tetap ada.
        crit_matrix = build_criteria_matrix(criteria)
        crit_weights, _ = calculate_weights(crit_matrix)
        mapped_weights = {
            crit.name: int(np.clip(np.rint(1 + w * 6), 1, 7))
            for crit, w in zip(criteria, crit_weights)
        }

        alt_norm = selected_matrix.astype(float)
        if alt_norm.size == 0:
            alt_norm = np.zeros((len(selected_alternatives), len(criteria)), dtype=float)

        for j in range(alt_norm.shape[1]):
            col = alt_norm[:, j]
            min_val = np.nanmin(col)
            max_val = np.nanmax(col)
            if max_val - min_val == 0 or np.isnan(max_val - min_val):
                alt_norm[:, j] = 4
            else:
                alt_norm[:, j] = 1 + (col - min_val) * 6 / (max_val - min_val)
        alt_norm = np.clip(np.rint(alt_norm), 1, 7).astype(int)

        experts = {}
        num_experts = 3
        for expert_idx in range(1, num_experts + 1):
            expert_name = f'PK{expert_idx}'
            experts[expert_name] = {}
            for alt_idx, alt in enumerate(selected_alternatives):
                experts[expert_name][alt.name] = {}
                for crit_idx, crit in enumerate(criteria):
                    base_rating = alt_norm[alt_idx, crit_idx]
                    adjusted = int(np.clip(base_rating + (expert_idx - 2), 1, 7))
                    experts[expert_name][alt.name][crit.name] = adjusted

        results = YagerMethod.run_analysis_with_data(mapped_weights, experts)

        ranked = sorted(results['group_results'].items(), key=lambda item: item[1], reverse=True)
        stage2_results = []
        for rank, (project_name, score) in enumerate(ranked, start=1):
            stage2_results.append({
                'id': None,
                'name': project_name,
                'score': float(score),
                'rank': rank
            })

        return {
            'results': stage2_results,
            'score_label': 'Skor KMKK',
            'details': {
                'q_values': results['q_values'],
                'num_experts': num_experts
            }
        }

    raise ValueError('Metode tahap 2 tidak valid')


def calculate_stage_three_results(stage3_method, criteria, alternatives, selected_indices, alt_values):
    selected_alternatives = [alternatives[idx] for idx in selected_indices]
    selected_matrix = alt_values[selected_indices, :]

    if stage3_method == 'yager':
        crit_matrix = build_criteria_matrix(criteria)
        crit_weights, _ = calculate_weights(crit_matrix)
        mapped_weights = {
            crit.name: int(np.clip(np.rint(1 + w * 6), 1, 7))
            for crit, w in zip(criteria, crit_weights)
        }

        alt_norm = selected_matrix.astype(float)
        if alt_norm.size == 0:
            alt_norm = np.zeros((len(selected_alternatives), len(criteria)), dtype=float)

        for j in range(alt_norm.shape[1]):
            col = alt_norm[:, j]
            min_val = np.nanmin(col)
            max_val = np.nanmax(col)
            if max_val - min_val == 0 or np.isnan(max_val - min_val):
                alt_norm[:, j] = 4
            else:
                alt_norm[:, j] = 1 + (col - min_val) * 6 / (max_val - min_val)
        alt_norm = np.clip(np.rint(alt_norm), 1, 7).astype(int)

        experts = {}
        num_experts = 3
        for expert_idx in range(1, num_experts + 1):
            expert_name = f'PK{expert_idx}'
            experts[expert_name] = {}
            for alt_idx, alt in enumerate(selected_alternatives):
                experts[expert_name][alt.name] = {}
                for crit_idx, crit in enumerate(criteria):
                    base_rating = alt_norm[alt_idx, crit_idx]
                    adjusted = int(np.clip(base_rating + (expert_idx - 2), 1, 7))
                    experts[expert_name][alt.name][crit.name] = adjusted

        results = YagerMethod.run_analysis_with_data(mapped_weights, experts)

        ranked = sorted(results['group_results'].items(), key=lambda item: item[1], reverse=True)
        stage3_results = []
        for rank, (project_name, score) in enumerate(ranked, start=1):
            stage3_results.append({
                'id': None,
                'name': project_name,
                'score': float(score),
                'rank': rank
            })

        return {
            'results': stage3_results,
            'score_label': 'Skor KMKK',
            'details': {
                'q_values': results['q_values'],
                'num_experts': num_experts
            }
        }

    raise ValueError('Metode tahap 3 tidak valid')

# Routes
@app.route('/')
def index():
    projects = Project.query.all()
    return render_template('index.html', projects=projects)

@app.route('/create_project', methods=['GET', 'POST'])
def create_project():
    if request.method == 'POST':
        name = request.form.get('name', '').strip() or 'Proyek Tanpa Nama'
        creator_name = request.form.get('creator_name', '').strip() or 'Tidak diketahui'
        project = Project(name=name, creator_name=creator_name)
        db.session.add(project)
        db.session.commit()
        return redirect(url_for('project_detail', project_id=project.id))
    return render_template('create_project.html')

@app.route('/project/<int:project_id>')
def project_detail(project_id):
    project = Project.query.get(project_id)
    if project is None:
        return redirect(url_for('index'))
    return render_template('project_detail.html', project=project)


@app.route('/project/<int:project_id>/hybrid_input', methods=['GET', 'POST'])
def hybrid_input(project_id):
    project = Project.query.get(project_id)
    if project is None:
        return redirect(url_for('index'))
    analysis_data = get_project_analysis_data(project)

    if analysis_data is None:
        return render_template('error.html', message='Kriteria dan alternatif harus ditambahkan terlebih dahulu')

    if len(analysis_data['alternatives']) < 2:
        return render_template('error.html', message='Model hybrid membutuhkan minimal 2 alternatif')

    if request.method == 'POST':
        stage1_method = request.form.get('stage1_method', 'mpe')
        stage2_method = request.form.get('stage2_method', 'ahp')
        stage3_method = request.form.get('stage3_method', 'yager')
        max_top_n = len(analysis_data['alternatives'])
        top_n = clamp_number(
            request.form.get('top_n'),
            min(3, max_top_n),
            2,
            max_top_n,
            int
        )
        top_m = clamp_number(
            request.form.get('top_m'),
            min(2, top_n),
            2,
            top_n,
            int
        )

        return redirect(url_for(
            'hybrid_results',
            project_id=project_id,
            stage1=stage1_method,
            stage2=stage2_method,
            stage3=stage3_method,
            top_n=top_n,
            top_m=top_m
        ))

    return render_template(
        'hybrid_input.html',
        project=project,
        stage1_options=HYBRID_STAGE1_LABELS,
        stage2_options=HYBRID_STAGE2_LABELS,
        stage3_options=HYBRID_STAGE3_LABELS,
        max_top_n=len(analysis_data['alternatives'])
    )


@app.route('/project/<int:project_id>/hybrid_results')
def hybrid_results(project_id):
    project = Project.query.get(project_id)
    if project is None:
        return redirect(url_for('index'))
    analysis_data = get_project_analysis_data(project)

    if analysis_data is None:
        return render_template('error.html', message='Kriteria dan alternatif harus ditambahkan terlebih dahulu')

    criteria = analysis_data['criteria']
    alternatives = analysis_data['alternatives']
    n_alt = len(alternatives)

    stage1_method = request.args.get('stage1', 'mpe')
    stage2_method = request.args.get('stage2', 'ahp')
    stage3_method = request.args.get('stage3', 'yager')
    requested_top_n = request.args.get('top_n', n_alt)
    requested_top_m = request.args.get('top_m', n_alt)

    try:
        top_n = int(requested_top_n)
    except (TypeError, ValueError):
        top_n = n_alt

    try:
        top_m = int(requested_top_m)
    except (TypeError, ValueError):
        top_m = min(3, n_alt)

    top_n = max(2, min(top_n, n_alt))
    top_m = max(2, min(top_m, top_n))

    if stage1_method not in HYBRID_STAGE1_LABELS or stage2_method not in HYBRID_STAGE2_LABELS or stage3_method not in HYBRID_STAGE3_LABELS:
        return render_template('error.html', message='Konfigurasi metode hybrid tidak valid')

    stage1_scores, stage1_score_label = get_stage_one_scores(
        stage1_method,
        analysis_data['crit_weights'],
        analysis_data['alt_values']
    )

    stage1_results = format_ranked_scores(alternatives, stage1_scores)
    selected_stage1_results = stage1_results[:top_n]
    selected_alt_ids = {item['id'] for item in selected_stage1_results}
    selected_indices = [idx for idx, alt in enumerate(alternatives) if alt.id in selected_alt_ids]

    stage2_data = calculate_stage_two_results(
        stage2_method,
        criteria,
        alternatives,
        selected_indices,
        analysis_data['alt_values']
    )

    selected_stage2_results = stage2_data['results'][:top_m]
    selected_stage2_ids = {item['id'] for item in selected_stage2_results}
    selected_stage2_indices = [idx for idx, alt in enumerate(alternatives) if alt.id in selected_stage2_ids]

    stage3_data = calculate_stage_three_results(
        stage3_method,
        criteria,
        alternatives,
        selected_stage2_indices,
        analysis_data['alt_values']
    )

    return render_template(
        'hybrid_results.html',
        project=project,
        stage1_method=stage1_method,
        stage2_method=stage2_method,
        stage3_method=stage3_method,
        stage1_label=HYBRID_STAGE1_LABELS[stage1_method],
        stage2_label=HYBRID_STAGE2_LABELS[stage2_method],
        stage3_label=HYBRID_STAGE3_LABELS[stage3_method],
        stage1_results=stage1_results,
        selected_stage1_results=selected_stage1_results,
        stage1_score_label=stage1_score_label,
        stage2_results=stage2_data['results'],
        stage2_score_label=stage2_data['score_label'],
        stage2_details=stage2_data['details'],
        selected_stage2_results=selected_stage2_results,
        stage3_results=stage3_data['results'],
        stage3_score_label=stage3_data['score_label'],
        stage3_details=stage3_data['details'],
        top_n=top_n,
        top_m=top_m
    )

@app.route('/project/<int:project_id>/add_criteria', methods=['GET', 'POST'])
def add_criteria(project_id):
    project = Project.query.get(project_id)
    if project is None:
        return redirect(url_for('index'))
    if request.method == 'POST':
        names = request.form.getlist('criteria')
        for name in names:
            name = name.strip()
            if name:
                criterion = Criterion(name=name, project=project)
                db.session.add(criterion)
        db.session.commit()
        return redirect(url_for('project_detail', project_id=project_id))
    return render_template('add_criteria.html', project=project)

@app.route('/project/<int:project_id>/add_alternatives', methods=['GET', 'POST'])
def add_alternatives(project_id):
    project = Project.query.get(project_id)
    if project is None:
        return redirect(url_for('index'))
    if request.method == 'POST':
        names = request.form.getlist('alternatives')
        existing_names = {alt.name.strip().lower() for alt in project.alternatives}
        submitted_names = set()
        for name in names:
            name = name.strip()
            name_key = name.lower()
            if name and name_key not in existing_names and name_key not in submitted_names:
                alternative = Alternative(name=name, project_id=project.id)
                db.session.add(alternative)
                submitted_names.add(name_key)
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            app.logger.exception('Gagal menyimpan alternatif untuk project %s', project_id)
            return render_template(
                'error.html',
                message='Alternatif belum bisa disimpan. Pastikan nama alternatif tidak kosong atau terlalu panjang.'
            ), 500
        return redirect(url_for('project_detail', project_id=project_id))
    return render_template('add_alternatives.html', project=project)

@app.route('/project/<int:project_id>/direct_input', methods=['GET', 'POST'])
def direct_input(project_id):
    project = Project.query.get(project_id)
    if project is None:
        return redirect(url_for('index'))
    criteria = project.criteria
    alternatives = project.alternatives
    
    if not criteria or not alternatives:
        return redirect(url_for('project_detail', project_id=project_id))
    
    if request.method == 'POST':
        # Clear existing direct values for this project
        DirectValue.query.filter_by(project_id=project_id).delete()
        
        # Save new direct values
        for alt in alternatives:
            for crit in criteria:
                value_key = f'value_{alt.id}_{crit.id}'
                value = request.form.get(value_key, '').strip()
                if value:
                    try:
                        numeric_value = float(value)
                        direct_value = DirectValue(
                            project_id=project_id,
                            alternative_id=alt.id,
                            criterion_id=crit.id,
                            value=numeric_value
                        )
                        db.session.add(direct_value)
                    except ValueError:
                        continue
        db.session.commit()
        return redirect(url_for('project_detail', project_id=project_id))
    
    # Get existing values for display
    existing_values = {}
    direct_values = DirectValue.query.filter_by(project_id=project_id).all()
    for dv in direct_values:
        existing_values[f'{dv.alternative_id}_{dv.criterion_id}'] = dv.value
    
    return render_template('direct_input.html', 
                         project=project, 
                         criteria=criteria, 
                         alternatives=alternatives,
                         existing_values=existing_values)

@app.route('/project/<int:project_id>/api/calculate_consistency', methods=['POST'])
def api_calculate_consistency(project_id):
    """API endpoint untuk menghitung consistency ratio secara real-time"""
    try:
        data = request.get_json()
        n = data.get('n', 0)
        comparisons = data.get('comparisons', {})
        
        if n <= 2:
            return jsonify({'cr': 0.0, 'status': 'ok', 'message': 'Konsisten (N <= 2)'})
        
        # Build matrix from form data
        matrix = np.ones((n, n))
        for key, value in comparisons.items():
            try:
                parts = key.split('_')
                if len(parts) == 2:
                    i, j = int(parts[0]), int(parts[1])
                    val = float(value)
                    if 0 < val <= 9.0:
                        matrix[i][j] = val
                        matrix[j][i] = 1 / val
            except:
                continue
        
        # Calculate weights and lambda_max
        weights, lambda_max = calculate_weights(matrix)
        ci = consistency_index(lambda_max, n)
        
        # Status: CR < 0.1 = good, 0.1-0.14 = acceptable, > 0.14 = bad
        if ci < 0.1:
            status = 'good'
            message = 'Perbandingan KONSISTEN ✓'
        elif ci < 0.14:
            status = 'warning'
            message = 'Perbandingan BORDERLINE - Sebaiknya diperbaiki'
        else:
            status = 'error'
            message = 'Perbandingan TIDAK KONSISTEN - Perlu diperbaiki'
        
        # Find most inconsistent pairs
        inconsistent_pairs = []
        for i in range(n):
            for j in range(i+1, n):
                # Check transitivity: if A=xB and B=yC, then A should be ≈xyC
                for k in range(n):
                    if k != i and k != j:
                        expected = matrix[i][k] * matrix[k][j]
                        actual = matrix[i][j]
                        if expected > 0:
                            ratio = actual / expected
                            if ratio > 1.5 or ratio < 0.67:  # Threshold untuk inkonsistensi
                                inconsistent_pairs.append({
                                    'i': i, 'j': j, 'k': k,
                                    'ratio': float(ratio),
                                    'description': f'Pasangan {i}-{j} vs {i}-{k}-{j}'
                                })
        
        # Sort by most inconsistent
        inconsistent_pairs.sort(key=lambda x: abs(1 - x['ratio']), reverse=True)
        
        return jsonify({
            'cr': float(ci),
            'status': status,
            'message': message,
            'lambda_max': float(lambda_max),
            'weights': [float(w) for w in weights],
            'inconsistent_pairs': inconsistent_pairs[:5]  # Top 5 most inconsistent
        })
    except Exception as e:
        return jsonify({'error': str(e), 'status': 'error'}), 400

@app.route('/project/<int:project_id>/compare_criteria', methods=['GET', 'POST'])
def compare_criteria(project_id):
    project = Project.query.get(project_id)
    if project is None:
        return redirect(url_for('index'))
    criteria = project.criteria
    n = len(criteria)
    if request.method == 'POST':
        clear_criteria_comparisons(criteria)
        for i in range(n):
            for j in range(i+1, n):
                value = clamp_number(request.form.get(f'comp_{i}_{j}'), 1.0 / 9.0, 1.0 / 9.0, 9.0)
                comp = Comparison(criterion_id=criteria[i].id, item1_id=i, item2_id=j, value=value, type='criteria')
                db.session.add(comp)
                # Add reciprocal
                comp_recip = Comparison(criterion_id=criteria[i].id, item1_id=j, item2_id=i, value=1/value, type='criteria')
                db.session.add(comp_recip)
        db.session.commit()
        return redirect(url_for('project_detail', project_id=project_id))

    existing_values = get_existing_comparison_values(
        Comparison.query.filter(
            Comparison.type == 'criteria',
            Comparison.criterion_id.in_([crit.id for crit in criteria])
        ).all(),
        n
    )
    return render_template('compare_criteria.html', project=project, criteria=criteria, existing_values=existing_values)

@app.route('/project/<int:project_id>/compare_alternatives/<int:criterion_id>', methods=['GET', 'POST'])
def compare_alternatives(project_id, criterion_id):
    project = Project.query.get(project_id)
    if project is None:
        return redirect(url_for('index'))
    criterion = Criterion.query.filter_by(id=criterion_id, project_id=project_id).first()
    if criterion is None:
        return redirect(url_for('project_detail', project_id=project_id))
    alternatives = project.alternatives
    n = len(alternatives)
    if request.method == 'POST':
        clear_alternative_comparisons(criterion_id)
        for i in range(n):
            for j in range(i+1, n):
                value = clamp_number(request.form.get(f'comp_{i}_{j}'), 1.0 / 9.0, 1.0 / 9.0, 9.0)
                comp = Comparison(criterion_id=criterion_id, item1_id=i, item2_id=j, value=value, type='alternatives')
                db.session.add(comp)
                comp_recip = Comparison(criterion_id=criterion_id, item1_id=j, item2_id=i, value=1/value, type='alternatives')
                db.session.add(comp_recip)
        db.session.commit()
        return redirect(url_for('project_detail', project_id=project_id))

    existing_values = get_existing_comparison_values(
        Comparison.query.filter_by(criterion_id=criterion_id, type='alternatives').all(),
        n
    )
    return render_template(
        'compare_alternatives.html',
        project=project,
        criterion=criterion,
        alternatives=alternatives,
        existing_values=existing_values
    )

@app.route('/project/<int:project_id>/results')
def results(project_id):
    project = Project.query.get(project_id)
    if project is None:
        return redirect(url_for('index'))
    criteria = project.criteria
    alternatives = project.alternatives
    n_crit = len(criteria)
    n_alt = len(alternatives)
    
    if n_crit == 0 or n_alt == 0:
        return render_template('error.html', message='Kriteria dan alternatif harus ditambahkan terlebih dahulu')

    criterion_ids = [crit.id for crit in criteria]

    # Build criteria matrix
    crit_matrix = np.ones((n_crit, n_crit))
    for comp in Comparison.query.filter(Comparison.type == 'criteria', Comparison.criterion_id.in_(criterion_ids)).all():
        if comp.item1_id < n_crit and comp.item2_id < n_crit:
            crit_matrix[comp.item1_id, comp.item2_id] = comp.value
            crit_matrix[comp.item2_id, comp.item1_id] = 1/comp.value
    
    crit_weights, lambda_crit = calculate_weights(crit_matrix)
    ci_crit = consistency_index(lambda_crit, n_crit)
    
    # Alternative matrices for each criterion
    alt_weights = []
    for crit in criteria:
        alt_matrix = np.ones((n_alt, n_alt))
        for comp in Comparison.query.filter_by(criterion_id=crit.id, type='alternatives').all():
            if 0 <= comp.item1_id < n_alt and 0 <= comp.item2_id < n_alt:
                alt_matrix[comp.item1_id, comp.item2_id] = comp.value
                alt_matrix[comp.item2_id, comp.item1_id] = 1/comp.value
        weights, _ = calculate_weights(alt_matrix)
        alt_weights.append(weights)
    
    alt_weights = np.array(alt_weights).T  # Shape: (n_alt, n_crit)
    
    # Overall scores
    overall_scores = alt_weights @ crit_weights
    
    results = []
    for i, alt in enumerate(alternatives):
        results.append({'name': alt.name, 'score': overall_scores[i]})
    
    results.sort(key=lambda x: x['score'], reverse=True)
    
    # Prepare criteria weights for visualization
    criteria_names = [crit.name for crit in criteria]
    criteria_weights = crit_weights.tolist()
    
    return render_template('results.html', 
                         project=project, 
                         results=results, 
                         ci_crit=ci_crit,
                         criteria_names=criteria_names,
                         criteria_weights=criteria_weights)


# ==================== ROUTES UNTUK METODE TAMBAHAN ====================

@app.route('/project/<int:project_id>/mpe_results')
def mpe_results(project_id):
    """Route untuk Metode Perbandingan Eksponensial (MPE)"""
    project = Project.query.get(project_id)
    if project is None:
        return redirect(url_for('index'))
    criteria = project.criteria
    alternatives = project.alternatives
    n_crit = len(criteria)
    n_alt = len(alternatives)
    
    if n_crit == 0 or n_alt == 0:
        return render_template('error.html', message='Kriteria dan alternatif harus ditambahkan terlebih dahulu')
    
    # Build criteria matrix dan hitung weights
    criterion_ids = [crit.id for crit in criteria]
    crit_matrix = np.ones((n_crit, n_crit))
    for comp in Comparison.query.filter(Comparison.type == 'criteria', Comparison.criterion_id.in_(criterion_ids)).all():
        crit_matrix[comp.item1_id, comp.item2_id] = comp.value
        crit_matrix[comp.item2_id, comp.item1_id] = 1/comp.value
    
    crit_weights, _ = calculate_weights(crit_matrix)
    
    # Ambil nilai alternatif dari perbandingan
    alt_values = extract_alternative_values(project, criteria, Comparison, DirectValue)
    
    # Hitung MPE scores
    mpe_basic = MPE.calculate_scores(crit_weights, alt_values)
    mpe_advanced = MPE.calculate_scores_advanced(crit_weights, alt_values)
    
    # Format results
    results_basic = []
    results_advanced = []
    for i, alt in enumerate(alternatives):
        results_basic.append({'name': alt.name, 'score': mpe_basic[i]})
        results_advanced.append({'name': alt.name, 'score': mpe_advanced[i]})
    
    results_basic.sort(key=lambda x: x['score'], reverse=True)
    results_advanced.sort(key=lambda x: x['score'], reverse=True)
    
    return render_template('mpe_results.html', 
                         project=project, 
                         results_basic=results_basic,
                         results_advanced=results_advanced)


@app.route('/project/<int:project_id>/bayes_results')
def bayes_results(project_id):
    """Route untuk Teorema Bayes dengan Pendekatan Nilai Harapan"""
    project = Project.query.get(project_id)
    if project is None:
        return redirect(url_for('index'))
    criteria = project.criteria
    alternatives = project.alternatives
    n_crit = len(criteria)
    n_alt = len(alternatives)
    
    if n_crit == 0 or n_alt == 0:
        return render_template('error.html', message='Kriteria dan alternatif harus ditambahkan terlebih dahulu')
    
    # Build criteria matrix dan hitung weights
    criterion_ids = [crit.id for crit in criteria]
    crit_matrix = np.ones((n_crit, n_crit))
    for comp in Comparison.query.filter(Comparison.type == 'criteria', Comparison.criterion_id.in_(criterion_ids)).all():
        crit_matrix[comp.item1_id, comp.item2_id] = comp.value
        crit_matrix[comp.item2_id, comp.item1_id] = 1/comp.value
    
    crit_weights, _ = calculate_weights(crit_matrix)
    
    # Ambil nilai alternatif
    alt_values = extract_alternative_values(project, criteria, Comparison, DirectValue)
    
    # Hitung Bayes results
    bayes_result = BayesMethod.calculate_expected_values(crit_weights, alt_values)
    
    # Format results
    results = []
    for i, alt in enumerate(alternatives):
        results.append({
            'name': alt.name,
            'posterior': bayes_result['posterior'][i],
            'expected_value': bayes_result['expected_values'][i],
            'prior': bayes_result['prior'][i]
        })
    
    results.sort(key=lambda x: x['expected_value'], reverse=True)
    
    return render_template('bayes_results.html', 
                         project=project, 
                         results=results,
                         bayes_summary={
                             'avg_posterior': np.mean(bayes_result['posterior']),
                             'max_posterior': np.max(bayes_result['posterior']),
                             'min_posterior': np.min(bayes_result['posterior'])
                         })


@app.route('/project/<int:project_id>/cpi_results')
def cpi_results(project_id):
    """Route untuk Composite Performance Index (CPI)"""
    project = Project.query.get(project_id)
    if project is None:
        return redirect(url_for('index'))
    criteria = project.criteria
    alternatives = project.alternatives
    n_crit = len(criteria)
    n_alt = len(alternatives)
    
    if n_crit == 0 or n_alt == 0:
        return render_template('error.html', message='Kriteria dan alternatif harus ditambahkan terlebih dahulu')
    
    # Build criteria matrix dan hitung weights
    criterion_ids = [crit.id for crit in criteria]
    crit_matrix = np.ones((n_crit, n_crit))
    for comp in Comparison.query.filter(Comparison.type == 'criteria', Comparison.criterion_id.in_(criterion_ids)).all():
        crit_matrix[comp.item1_id, comp.item2_id] = comp.value
        crit_matrix[comp.item2_id, comp.item1_id] = 1/comp.value
    
    crit_weights, _ = calculate_weights(crit_matrix)
    
    # Ambil nilai alternatif
    alt_values = extract_alternative_values(project, criteria, Comparison, DirectValue)
    
    # Hitung semua CPI methods
    cpi_report = CPI.calculate_full_cpi_report(crit_weights, alt_values)
    
    # Format results untuk setiap metode
    results_data = {}
    for method_name, scores in cpi_report.items():
        results = []
        for i, alt in enumerate(alternatives):
            results.append({'name': alt.name, 'score': scores[i]})
        results.sort(key=lambda x: x['score'], reverse=True)
        results_data[method_name] = results
    
    # Hitung consistency for average CPI
    consistency = CPI.calculate_consistency_measure(cpi_report['average'])
    
    return render_template('cpi_results.html', 
                         project=project,
                         results_data=results_data,
                         consistency=consistency,
                         criteria=criteria,
                         alternatives=alternatives)


@app.route('/delete_project/<int:project_id>', methods=['POST'])
def delete_project(project_id):
    project = Project.query.get(project_id)
    if project is None:
        return redirect(url_for('index'))
    db.session.delete(project)
    db.session.commit()
    return redirect(url_for('index'))


# ==================== ROUTES UNTUK SAW (Simple Additive Weighting) ====================

@app.route('/project/<int:project_id>/saw_input', methods=['GET', 'POST'])
def saw_input(project_id):
    """Route untuk input bobot dan tipe kriteria untuk SAW"""
    project = Project.query.get(project_id)
    if project is None:
        return redirect(url_for('index'))
    criteria = project.criteria
    alternatives = project.alternatives
    
    if len(criteria) == 0 or len(alternatives) == 0:
        return render_template('error.html', message='Kriteria dan alternatif harus ditambahkan terlebih dahulu')
    
    if request.method == 'POST':
        # Simpan tipe kriteria dan bobot
        for crit in criteria:
            is_benefit = request.form.get(f'type_{crit.id}') == 'benefit'
            weight = clamp_number(request.form.get(f'weight_{crit.id}'), 1.0, 0.0)
            
            # Update atau create CriterionType
            crit_type = CriterionType.query.filter_by(criterion_id=crit.id).first()
            if not crit_type:
                crit_type = CriterionType(criterion_id=crit.id, is_benefit=is_benefit, weight_saw=weight)
                db.session.add(crit_type)
            else:
                crit_type.is_benefit = is_benefit
                crit_type.weight_saw = weight
        
        db.session.commit()
        return redirect(url_for('saw_results', project_id=project_id))
    
    # Ambil data yang sudah ada
    criterion_data = []
    for crit in criteria:
        crit_type = CriterionType.query.filter_by(criterion_id=crit.id).first()
        criterion_data.append({
            'criterion': crit,
            'is_benefit': crit_type.is_benefit if crit_type else True,
            'weight': crit_type.weight_saw if crit_type else 1.0
        })
    
    return render_template('saw_input.html', project=project, criterion_data=criterion_data, alternatives=alternatives)


@app.route('/project/<int:project_id>/saw_results')
def saw_results(project_id):
    """Route untuk hasil perhitungan SAW"""
    project = Project.query.get(project_id)
    if project is None:
        return redirect(url_for('index'))
    criteria = project.criteria
    alternatives = project.alternatives
    
    if len(criteria) == 0 or len(alternatives) == 0:
        return render_template('error.html', message='Kriteria dan alternatif harus ditambahkan terlebih dahulu')
    
    # Ambil data kriteria
    criterion_configs = []
    for crit in criteria:
        crit_type = CriterionType.query.filter_by(criterion_id=crit.id).first()
        if not crit_type:
            crit_type = CriterionType(criterion_id=crit.id, is_benefit=True, weight_saw=1.0)
            db.session.add(crit_type)
        criterion_configs.append({
            'criterion': crit,
            'is_benefit': crit_type.is_benefit,
            'weight': crit_type.weight_saw
        })
    db.session.commit()
    
    try:
        # Ambil nilai alternatif
        alt_values = extract_alternative_values(project, criteria, Comparison, DirectValue)
        
        # Hitung SAW
        saw_engine = SAW(alt_values, [cfg['is_benefit'] for cfg in criterion_configs])
        saw_results = saw_engine.calculate(np.array([cfg['weight'] for cfg in criterion_configs]))
        
        # Format results
        results = []
        for i, alt in enumerate(alternatives):
            results.append({
                'name': alt.name,
                'score': float(saw_results['final_scores'][i]),
                'rank': int(saw_results['rankings'][i])
            })
        
        results.sort(key=lambda x: x['rank'])
        
        return render_template('saw_results.html', 
                             project=project,
                             results=results,
                             normalized_matrix=[[float(x) for x in row] for row in saw_results['normalized_matrix'].tolist()],
                             weighted_matrix=[[float(x) for x in row] for row in saw_results['weighted_matrix'].tolist()],
                             final_scores=[float(x) for x in saw_results['final_scores']],
                             criteria=criteria,
                             alternatives=alternatives,
                             criterion_configs=criterion_configs)
    except Exception:
        app.logger.exception('Gagal menghitung hasil SAW untuk project %s', project_id)
        return render_template(
            'error.html',
            message='Hasil SAW belum bisa ditampilkan. Pastikan kriteria, alternatif, dan perbandingan alternatif sudah diisi dengan benar.'
        ), 500


# ==================== ROUTES UNTUK PROMETHEE II ====================

@app.route('/project/<int:project_id>/promethee_input', methods=['GET', 'POST'])
def promethee_input(project_id):
    """Route untuk input parameter PROMETHEE"""
    project = Project.query.get(project_id)
    if project is None:
        return redirect(url_for('index'))
    criteria = project.criteria
    alternatives = project.alternatives
    
    if len(criteria) == 0 or len(alternatives) == 0:
        return render_template('error.html', message='Kriteria dan alternatif harus ditambahkan terlebih dahulu')
    
    if request.method == 'POST':
        # Simpan parameter PROMETHEE
        for crit in criteria:
            is_benefit = request.form.get(f'type_{crit.id}') == 'benefit'
            weight = clamp_number(request.form.get(f'weight_{crit.id}'), 1.0, 0.0)
            p_threshold = clamp_number(request.form.get(f'p_{crit.id}'), 0.5, 0.0)
            q_threshold = clamp_number(request.form.get(f'q_{crit.id}'), 0.1, 0.0)
            if q_threshold > p_threshold:
                q_threshold = p_threshold
            
            # Update atau create CriterionType
            crit_type = CriterionType.query.filter_by(criterion_id=crit.id).first()
            if not crit_type:
                crit_type = CriterionType(criterion_id=crit.id, is_benefit=is_benefit, weight_promethee=weight)
                db.session.add(crit_type)
            else:
                crit_type.is_benefit = is_benefit
                crit_type.weight_promethee = weight
            
            # Update atau create PrometheeParameter
            prom_param = PrometheeParameter.query.filter_by(criterion_id=crit.id).first()
            if not prom_param:
                prom_param = PrometheeParameter(criterion_id=crit.id, p_threshold=p_threshold, q_threshold=q_threshold)
                db.session.add(prom_param)
            else:
                prom_param.p_threshold = p_threshold
                prom_param.q_threshold = q_threshold
        
        db.session.commit()
        return redirect(url_for('promethee_results', project_id=project_id))
    
    # Ambil data yang sudah ada
    criterion_data = []
    for crit in criteria:
        crit_type = CriterionType.query.filter_by(criterion_id=crit.id).first()
        prom_param = PrometheeParameter.query.filter_by(criterion_id=crit.id).first()
        criterion_data.append({
            'criterion': crit,
            'is_benefit': crit_type.is_benefit if crit_type else True,
            'weight': crit_type.weight_promethee if crit_type else 1.0,
            'p_threshold': prom_param.p_threshold if prom_param else 0.5,
            'q_threshold': prom_param.q_threshold if prom_param else 0.1
        })
    
    return render_template('promethee_input.html', project=project, criterion_data=criterion_data, alternatives=alternatives)


@app.route('/project/<int:project_id>/promethee_results')
def promethee_results(project_id):
    """Route untuk hasil perhitungan PROMETHEE II"""
    project = Project.query.get(project_id)
    if project is None:
        return redirect(url_for('index'))
    criteria = project.criteria
    alternatives = project.alternatives
    
    if len(criteria) == 0 or len(alternatives) == 0:
        return render_template('error.html', message='Kriteria dan alternatif harus ditambahkan terlebih dahulu')
    
    # Ambil data kriteria
    criterion_configs = []
    promethee_params = []
    for crit in criteria:
        crit_type = CriterionType.query.filter_by(criterion_id=crit.id).first()
        if not crit_type:
            crit_type = CriterionType(criterion_id=crit.id, is_benefit=True, weight_promethee=1.0)
            db.session.add(crit_type)
        
        prom_param = PrometheeParameter.query.filter_by(criterion_id=crit.id).first()
        if not prom_param:
            prom_param = PrometheeParameter(criterion_id=crit.id, p_threshold=0.5, q_threshold=0.1)
            db.session.add(prom_param)
        
        criterion_configs.append({
            'criterion': crit,
            'is_benefit': crit_type.is_benefit,
            'weight': crit_type.weight_promethee
        })
        promethee_params.append({
            'criterion_id': crit.id,
            'p': prom_param.p_threshold,
            'q': prom_param.q_threshold
        })
    db.session.commit()
    
    # Ambil nilai alternatif
    alt_values = extract_alternative_values(project, criteria, Comparison, DirectValue)
    
    # Hitung PROMETHEE
    prom_engine = PROMETHEE(alt_values, [cfg['is_benefit'] for cfg in criterion_configs])
    prom_results = prom_engine.calculate(
        np.array([cfg['weight'] for cfg in criterion_configs]),
        [(p['p'], p['q']) for p in promethee_params]
    )
    
    # Pastikan semua hasil diubah jadi tipe native Python untuk Jinja
    prom_results['phi_plus'] = prom_results['phi_plus'].tolist()
    prom_results['phi_minus'] = prom_results['phi_minus'].tolist()
    prom_results['phi_net'] = prom_results['phi_net'].tolist()
    prom_results['rankings'] = prom_results['rankings'].tolist()
    prom_results['aggregate_index'] = [row.tolist() for row in prom_results['aggregate_index']]
    prom_results['preference_degrees'] = [row.tolist() for row in prom_results['preference_degrees']]

    # Format results
    results = []
    for i, alt in enumerate(alternatives):
        results.append({
            'name': alt.name,
            'phi_plus': float(prom_results['phi_plus'][i]),
            'phi_minus': float(prom_results['phi_minus'][i]),
            'phi_net': float(prom_results['phi_net'][i]),
            'rank': int(prom_results['rankings'][i])
        })
    
    results.sort(key=lambda x: x['rank'])
    
    return render_template('promethee_results.html',
                         project=project,
                         results=results,
                         criteria=criteria,
                         alternatives=alternatives,
                         criterion_configs=criterion_configs,
                         promethee_params=promethee_params,
                         prom_details=prom_results)


# ==================== ROUTE PERBANDINGAN METODE ====================

@app.route('/project/<int:project_id>/method_comparison')
def method_comparison(project_id):
    """Route untuk perbandingan hasil SAW vs PROMETHEE II"""
    project = Project.query.get(project_id)
    if project is None:
        return redirect(url_for('index'))
    criteria = project.criteria
    alternatives = project.alternatives
    
    if len(criteria) == 0 or len(alternatives) == 0:
        return render_template('error.html', message='Kriteria dan alternatif harus ditambahkan terlebih dahulu')
    
    # Ambil nilai alternatif
    alt_values = extract_alternative_values(project, criteria, Comparison, DirectValue)
    
    # Ambil konfigurasi kriteria
    criterion_configs = []
    promethee_params = []
    for crit in criteria:
        crit_type = CriterionType.query.filter_by(criterion_id=crit.id).first()
        if not crit_type:
            crit_type = CriterionType(criterion_id=crit.id, is_benefit=True, 
                                     weight_saw=1.0, weight_promethee=1.0)
            db.session.add(crit_type)
        
        prom_param = PrometheeParameter.query.filter_by(criterion_id=crit.id).first()
        if not prom_param:
            prom_param = PrometheeParameter(criterion_id=crit.id, p_threshold=0.5, q_threshold=0.1)
            db.session.add(prom_param)
        
        criterion_configs.append({
            'criterion': crit,
            'is_benefit': crit_type.is_benefit,
            'weight_saw': crit_type.weight_saw,
            'weight_promethee': crit_type.weight_promethee
        })
        promethee_params.append({
            'criterion_id': crit.id,
            'p': prom_param.p_threshold,
            'q': prom_param.q_threshold
        })
    db.session.commit()
    
    # Hitung SAW
    saw_engine = SAW(alt_values, [cfg['is_benefit'] for cfg in criterion_configs])
    saw_results = saw_engine.calculate(np.array([cfg['weight_saw'] for cfg in criterion_configs]))
    
    # Hitung PROMETHEE
    prom_engine = PROMETHEE(alt_values, [cfg['is_benefit'] for cfg in criterion_configs])
    prom_results = prom_engine.calculate(
        np.array([cfg['weight_promethee'] for cfg in criterion_configs]),
        [(p['p'], p['q']) for p in promethee_params]
    )
    
    # Format results untuk perbandingan
    comparison_results = []
    for i, alt in enumerate(alternatives):
        comparison_results.append({
            'name': alt.name,
            'saw_score': float(saw_results['final_scores'][i]),
            'saw_rank': int(saw_results['rankings'][i]),
            'promethee_phi': float(prom_results['phi_net'][i]),
            'promethee_rank': int(prom_results['rankings'][i]),
            'saw_phi_plus': float(prom_results['phi_plus'][i]),
            'saw_phi_minus': float(prom_results['phi_minus'][i]),
            'saw_bar': min(float(saw_results['final_scores'][i]) * 100, 100),
            'promethee_bar': min(abs(float(prom_results['phi_net'][i])) * 100, 100)
        })

    consistent_items = [result['name'] for result in comparison_results if result['saw_rank'] == result['promethee_rank']]
    max_diff = max((abs(result['saw_rank'] - result['promethee_rank']) for result in comparison_results), default=0)

    return render_template('comparison_results.html',
                         project=project,
                         comparison_results=comparison_results,
                         criteria=criteria,
                         alternatives=alternatives,
                         consistent_items=consistent_items,
                         max_diff=max_diff)


# ==================== ROUTE YAGER KMKK ====================

@app.route('/project/<int:project_id>/yager_input', methods=['GET', 'POST'])
def yager_input(project_id):
    """Route untuk input bobot kriteria dan penilaian pakar untuk Yager KMKK"""
    project = Project.query.get(project_id)
    if project is None:
        return redirect(url_for('index'))
    criteria = project.criteria
    alternatives = project.alternatives
    
    if len(criteria) == 0 or len(alternatives) == 0:
        return render_template('error.html', message='Kriteria dan alternatif harus ditambahkan terlebih dahulu')
    
    # Skala kualitatif untuk dropdown
    scale_options = [
        {'value': 7, 'label': 'S (Sempurna)'},
        {'value': 6, 'label': 'SB (Sangat Baik)'},
        {'value': 5, 'label': 'B (Baik)'},
        {'value': 4, 'label': 'Sd (Sedang)'},
        {'value': 3, 'label': 'K (Kurang)'},
        {'value': 2, 'label': 'SK (Sangat Kurang)'},
        {'value': 1, 'label': 'BS (Buruk Sekali)'}
    ]
    
    if request.method == 'POST':
        # Simpan ke database dan session agar data tetap ada lintas halaman/perangkat sesi.
        session['yager_data'] = save_yager_data(project_id, criteria, alternatives, request.form)
        
        return redirect(url_for('yager_results', project_id=project_id))
    
    # Ambil data yang sudah ada dari database, fallback ke session untuk kompatibilitas data lama.
    yager_data = load_saved_yager_data(project_id)
    if not yager_data['criteria_weights'] and not yager_data['expert_ratings']:
        yager_data = session.get('yager_data', {})

    saved_criteria_weights = yager_data.get('criteria_weights', {})
    saved_expert_ratings = yager_data.get('expert_ratings', {})
    saved_num_experts = clamp_number(
        request.args.get('experts', yager_data.get('num_experts', 3)),
        3,
        2,
        10,
        int
    )
    
    return render_template('yager_input.html', 
                         project=project, 
                         criteria=criteria, 
                         alternatives=alternatives,
                         scale_options=scale_options,
                         saved_criteria_weights=saved_criteria_weights,
                         saved_expert_ratings=saved_expert_ratings,
                         saved_num_experts=saved_num_experts)


@app.route('/project/<int:project_id>/yager_results')
def yager_results(project_id):
    """Route untuk hasil perhitungan Yager KMKK"""
    project = Project.query.get(project_id)
    if project is None:
        return redirect(url_for('index'))
    criteria = project.criteria
    alternatives = project.alternatives
    
    if len(criteria) == 0 or len(alternatives) == 0:
        return render_template('error.html', message='Kriteria dan alternatif harus ditambahkan terlebih dahulu')
    
    # Ambil data dari session
    yager_data = load_saved_yager_data(project_id)
    if not yager_data['criteria_weights'] and not yager_data['expert_ratings']:
        yager_data = session.get('yager_data')

    if not yager_data:
        return redirect(url_for('yager_input', project_id=project_id))
    
    # Konversi data untuk YagerMethod
    criteria_weights = {}
    for crit in criteria:
        criteria_weights[crit.name] = yager_data['criteria_weights'].get(str(crit.id), 4)
    
    experts = {}
    for expert_name, expert_data in yager_data['expert_ratings'].items():
        experts[expert_name] = {}
        for alt in alternatives:
            experts[expert_name][alt.name] = {}
            for crit in criteria:
                rating = expert_data.get(str(alt.id), {}).get(str(crit.id), 4)
                experts[expert_name][alt.name][crit.name] = rating
    
    # Jalankan analisis
    results = YagerMethod.run_analysis_with_data(criteria_weights, experts)
    
    # Tambahkan data untuk template
    results['scale_map'] = YagerMethod.SCALE_MAP
    results['sorted_qualitative'] = {}
    for project_name, ratings in results['sorted_opinions'].items():
        results['sorted_qualitative'][project_name] = [YagerMethod.SCALE_MAP[r] for r in ratings]
    
    return render_template('yager_results.html', 
                         project=project, 
                         results=results,
                         criteria=criteria,
                         alternatives=alternatives)


register_dddm_routes(app, db, Project, Criterion, Alternative, DirectValue, CriterionType, PrometheeParameter)


def ensure_database_schema():
    db.create_all()

    inspector = inspect(db.engine)
    project_columns = {column['name'] for column in inspector.get_columns('project')}
    if 'creator_name' not in project_columns:
        db.session.execute(text(
            "ALTER TABLE project ADD COLUMN creator_name VARCHAR(100) NOT NULL DEFAULT 'Tidak diketahui'"
        ))
        db.session.commit()

    criterion_columns = {column['name'] for column in inspector.get_columns('criterion')}
    if 'source' not in criterion_columns:
        db.session.execute(text(
            "ALTER TABLE criterion ADD COLUMN source VARCHAR(20) NOT NULL DEFAULT 'manual'"
        ))
        db.session.commit()

    alternative_columns = {column['name'] for column in inspector.get_columns('alternative')}
    if 'source' not in alternative_columns:
        db.session.execute(text(
            "ALTER TABLE alternative ADD COLUMN source VARCHAR(20) NOT NULL DEFAULT 'manual'"
        ))
        db.session.commit()


@app.errorhandler(Exception)
def handle_exception(e):
    if isinstance(e, HTTPException):
        return render_template('error.html', message=e.description), e.code

    app.logger.exception('Terjadi error tidak terduga')
    return render_template(
        'error.html',
        message='Terjadi kesalahan tidak terduga. Silakan kembali dan periksa kembali data yang diinput.'
    ), 500


with app.app_context():
    ensure_database_schema()


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)), debug=False)
