from datetime import datetime

from flask import Blueprint, jsonify, redirect, render_template, request, url_for

from services.analytics_engine import AnalyticsEngine
from services.data_pipeline import DDDMDataStore, DataPipeline
from services.decision_engine import DataDrivenDecisionEngine


def register_dddm_routes(app, db, Project, Criterion, Alternative, DirectValue, CriterionType, PrometheeParameter):
    blueprint = Blueprint('dddm', __name__, url_prefix='/dddm')
    canonical_criteria = DataDrivenDecisionEngine.CRITERIA
    canonical_keys = [key for key, _, _, _ in canonical_criteria]
    canonical_costs = {key for key, _, is_benefit, _ in canonical_criteria if not is_benefit}

    def normalize_key(value):
        return ''.join(char.lower() if char.isalnum() else '_' for char in str(value)).strip('_')

    def project_redirect(project_id, status):
        if project_id is not None:
            return redirect(url_for('dddm.project_dashboard', project_id=project_id, status=status))
        return redirect(url_for('dddm.home', status=status))

    def build_project_store(project):
        criteria = list(project.criteria)
        alternatives = list(project.alternatives)
        direct_values = DirectValue.query.filter_by(project_id=project.id).all()
        value_lookup = {
            (value.alternative_id, value.criterion_id): float(value.value)
            for value in direct_values
        }

        label_to_key = {
            normalize_key(label): key
            for key, label, _, _ in canonical_criteria
        }
        used_keys = set()
        criterion_key_map = {}
        sequential_keys = iter(canonical_keys)

        for criterion in criteria:
            normalized = normalize_key(criterion.name)
            key = normalized if normalized in canonical_keys else label_to_key.get(normalized)

            if key is None:
                key = next((candidate for candidate in sequential_keys if candidate not in used_keys), None)

            if key is not None:
                criterion_key_map[criterion.id] = key
                used_keys.add(key)

        reactor_rows = []
        total_alternatives = max(1, len(alternatives))
        for index, alternative in enumerate(alternatives):
            row = {'reactor': alternative.name}
            numeric_values = []

            for criterion in criteria:
                key = criterion_key_map.get(criterion.id)
                value = value_lookup.get((alternative.id, criterion.id))
                if key is None or value is None:
                    continue
                row[key] = value
                numeric_values.append(value)

            base_score = (
                sum(numeric_values) / len(numeric_values)
                if numeric_values
                else 50 + ((index + 1) / (total_alternatives + 1) * 30)
            )

            for key in canonical_keys:
                if key in row:
                    continue
                if key == 'deployment_year':
                    row[key] = 2030 + index
                elif key in canonical_costs:
                    row[key] = max(1, 100 - base_score)
                else:
                    row[key] = base_score

            reactor_rows.append(row)

        return {
            'reactor_data': reactor_rows,
            'energy_demand': DDDMDataStore(app.instance_path, project_id=project.id).load().get('energy_demand', []),
            'sources': [
                {
                    'source_type': 'project',
                    'source_name': f'Data proyek: {project.name}',
                    'row_count': len(reactor_rows),
                    'columns': ['reactor'] + canonical_keys,
                    'imported_at': datetime.utcnow().isoformat(timespec='seconds'),
                }
            ],
            'last_updated': datetime.utcnow().isoformat(timespec='seconds'),
        }

    def is_project_seed_only(store_data):
        sources = store_data.get('sources', [])
        return bool(sources) and all(source.get('source_type') == 'project' for source in sources)

    def is_default_sample_only(store_data):
        sources = store_data.get('sources', [])
        return bool(sources) and all(source.get('source_type') == 'sample' for source in sources)

    def apply_project_dashboard_copy(project, dashboard):
        scenario_labels = {
            'base': 'Baseline Keputusan',
            'accelerated': 'Skenario Akselerasi',
            'safety_first': 'Skenario Risiko Rendah',
            'industrialization': 'Skenario Efisiensi',
        }
        scenario_focus = {
            'base': f'Gunakan hasil baseline sebagai acuan awal pemilihan alternatif untuk proyek {project.name}.',
            'accelerated': 'Prioritaskan alternatif dengan skor kesiapan dan performa paling kuat untuk keputusan cepat.',
            'safety_first': 'Utamakan alternatif dengan risiko lebih rendah dan stabilitas penilaian yang lebih baik.',
            'industrialization': 'Pilih alternatif yang memberi keseimbangan terbaik antara manfaat, biaya, dan kesiapan implementasi.',
        }

        for key, scenario in dashboard.get('scenarios', {}).items():
            scenario['label'] = scenario_labels.get(key, scenario.get('label', key.title()))
            scenario['policy_focus'] = scenario_focus.get(key, 'Gunakan sebagai pembanding skenario keputusan proyek.')

        return dashboard

    def get_store(project_id=None):
        return DDDMDataStore(app.instance_path, project_id=project_id)

    def wants_json_response():
        return (
            request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            or request.form.get('ajax') == '1'
            or request.accept_mimetypes['application/json'] >= request.accept_mimetypes['text/html']
        )

    def clear_dddm_synced_project_rows(project_id):
        dddm_criteria = Criterion.query.filter_by(project_id=project_id, source='dddm').all()
        dddm_alternatives = Alternative.query.filter_by(project_id=project_id, source='dddm').all()
        dddm_criterion_ids = [criterion.id for criterion in dddm_criteria]
        dddm_alternative_ids = [alternative.id for alternative in dddm_alternatives]

        if dddm_criterion_ids:
            DirectValue.query.filter(
                DirectValue.project_id == project_id,
                DirectValue.criterion_id.in_(dddm_criterion_ids)
            ).delete(synchronize_session=False)
            CriterionType.query.filter(
                CriterionType.criterion_id.in_(dddm_criterion_ids)
            ).delete(synchronize_session=False)
            PrometheeParameter.query.filter(
                PrometheeParameter.criterion_id.in_(dddm_criterion_ids)
            ).delete(synchronize_session=False)

        if dddm_alternative_ids:
            DirectValue.query.filter(
                DirectValue.project_id == project_id,
                DirectValue.alternative_id.in_(dddm_alternative_ids)
            ).delete(synchronize_session=False)

        for criterion in dddm_criteria:
            db.session.delete(criterion)
        for alternative in dddm_alternatives:
            db.session.delete(alternative)

        db.session.commit()

    def payload(project_id=None):
        store = get_store(project_id)
        store_data = store.load()
        if project_id is not None and (
            not store.store_path.exists()
            or is_project_seed_only(store_data)
            or is_default_sample_only(store_data)
        ):
            project = Project.query.get_or_404(project_id)
            store_data = store.save(build_project_store(project))
        if DataPipeline.should_refresh(store_data):
            store_data = store.save(DataPipeline.refresh_from_open_sources(store_data))
        dashboard = AnalyticsEngine.build_dashboard_payload(store_data)
        if project_id is not None:
            project = Project.query.get_or_404(project_id)
            dashboard = apply_project_dashboard_copy(project, dashboard)
        decision = DataDrivenDecisionEngine.calculate(dashboard['reactors'], dashboard['risk'])
        dashboard['decision'] = decision
        return dashboard

    @blueprint.route('/')
    def home():
        projects = Project.query.all()
        dashboard = payload()
        return render_template(
            'dddm_dashboard.html',
            dashboard=dashboard,
            projects=projects,
            active_project=None,
            status=request.args.get('status'),
        )

    @blueprint.route('/project/<int:project_id>')
    def project_dashboard(project_id):
        project = Project.query.get_or_404(project_id)
        dashboard = payload(project_id=project_id)
        return render_template(
            'dddm_dashboard.html',
            dashboard=dashboard,
            projects=Project.query.all(),
            active_project=project,
            status=request.args.get('status'),
        )

    @blueprint.route('/api/dashboard')
    @blueprint.route('/project/<int:project_id>/api/dashboard')
    def dashboard_api(project_id=None):
        return jsonify(payload(project_id=project_id))

    @blueprint.route('/import/file', methods=['POST'])
    @blueprint.route('/project/<int:project_id>/import/file', methods=['POST'])
    def import_file(project_id=None):
        dataset = request.form.get('dataset', 'reactor_data')
        uploaded = request.files.get('file')
        if not uploaded or uploaded.filename == '':
            return project_redirect(project_id, 'file-kosong')

        try:
            filename = uploaded.filename.lower()
            if filename.endswith('.csv'):
                rows = DataPipeline.read_csv(uploaded)
                source_type = 'csv'
            elif filename.endswith('.xlsx'):
                rows = DataPipeline.read_excel(uploaded)
                source_type = 'excel'
            else:
                return project_redirect(project_id, 'format-tidak-didukung')

            store = get_store(project_id)
            store.append_rows(dataset, rows, source_type, uploaded.filename)
            if wants_json_response():
                return jsonify(payload(project_id=project_id))
            return project_redirect(project_id, 'import-berhasil')
        except Exception as exc:
            app.logger.exception('Gagal import file CSV/Excel untuk project %s', project_id)
            if wants_json_response():
                return jsonify({'error': str(exc)}), 400
            return project_redirect(project_id, 'import-gagal')

    @blueprint.route('/import/api', methods=['POST'])
    @blueprint.route('/project/<int:project_id>/import/api', methods=['POST'])
    def import_api(project_id=None):
        dataset = request.form.get('dataset', 'reactor_data')
        url = request.form.get('api_url', '').strip()
        if not url:
            return project_redirect(project_id, 'url-kosong')

        rows = DataPipeline.read_api(url)
        store = get_store(project_id)
        store.append_rows(dataset, rows, 'api', url)
        if wants_json_response():
            return jsonify(payload(project_id=project_id))
        return project_redirect(project_id, 'api-berhasil')

    @blueprint.route('/import/database', methods=['POST'])
    @blueprint.route('/project/<int:project_id>/import/database', methods=['POST'])
    def import_database(project_id=None):
        dataset = request.form.get('dataset', 'reactor_data')
        sqlite_path = request.form.get('sqlite_path', '').strip()
        query = request.form.get('query', '').strip()
        if not sqlite_path or not query:
            return project_redirect(project_id, 'database-input-kurang')

        rows = DataPipeline.read_database(sqlite_path, query)
        store = get_store(project_id)
        store.append_rows(dataset, rows, 'database', sqlite_path)
        if wants_json_response():
            return jsonify(payload(project_id=project_id))
        return project_redirect(project_id, 'database-berhasil')

    @blueprint.route('/reset', methods=['POST'])
    @blueprint.route('/project/<int:project_id>/reset', methods=['POST'])
    def reset_data(project_id=None):
        store = get_store(project_id)
        if project_id is not None:
            project = Project.query.get_or_404(project_id)
            clear_dddm_synced_project_rows(project_id)
            store.save(build_project_store(project))
        else:
            store.reset()
        return project_redirect(project_id, 'data-reset')

    @blueprint.route('/refresh', methods=['POST'])
    @blueprint.route('/project/<int:project_id>/refresh', methods=['POST'])
    def refresh_data(project_id=None):
        store = get_store(project_id)
        refreshed = DataPipeline.refresh_from_open_sources(store.load())
        store.save(refreshed)
        return project_redirect(project_id, 'data-refresh')

    @blueprint.route('/project/<int:project_id>/sync', methods=['POST'])
    def sync_project(project_id):
        project = Project.query.get_or_404(project_id)
        dashboard = payload(project_id=project_id)
        DataDrivenDecisionEngine.sync_project(
            db,
            project,
            Criterion,
            Alternative,
            DirectValue,
            CriterionType,
            PrometheeParameter,
            dashboard['reactors'],
        )
        return redirect(url_for('project_detail', project_id=project.id))

    app.register_blueprint(blueprint)
