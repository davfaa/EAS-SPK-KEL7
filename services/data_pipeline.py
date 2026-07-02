import csv
import json
import os
import sqlite3
import urllib.error
import urllib.request
import zipfile
from copy import deepcopy
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path
from xml.etree import ElementTree

from models.dddm import DataSourceRecord


DEFAULT_REACTOR_DATA = [
    {
        'reactor': 'Sodium-cooled Fast Reactor',
        'technology_readiness': 82,
        'safety_score': 78,
        'capital_cost_usd_kw': 5800,
        'waste_reduction': 86,
        'fuel_efficiency': 88,
        'grid_flexibility': 68,
        'deployment_year': 2034,
        'local_supply_chain': 54,
        'regulatory_complexity': 70,
        'public_acceptance': 58,
    },
    {
        'reactor': 'Very High Temperature Reactor',
        'technology_readiness': 76,
        'safety_score': 84,
        'capital_cost_usd_kw': 6200,
        'waste_reduction': 62,
        'fuel_efficiency': 74,
        'grid_flexibility': 72,
        'deployment_year': 2036,
        'local_supply_chain': 49,
        'regulatory_complexity': 66,
        'public_acceptance': 61,
    },
    {
        'reactor': 'Molten Salt Reactor',
        'technology_readiness': 69,
        'safety_score': 88,
        'capital_cost_usd_kw': 5400,
        'waste_reduction': 82,
        'fuel_efficiency': 83,
        'grid_flexibility': 80,
        'deployment_year': 2038,
        'local_supply_chain': 43,
        'regulatory_complexity': 74,
        'public_acceptance': 64,
    },
    {
        'reactor': 'Gas-cooled Fast Reactor',
        'technology_readiness': 58,
        'safety_score': 76,
        'capital_cost_usd_kw': 6900,
        'waste_reduction': 78,
        'fuel_efficiency': 81,
        'grid_flexibility': 70,
        'deployment_year': 2039,
        'local_supply_chain': 39,
        'regulatory_complexity': 79,
        'public_acceptance': 55,
    },
    {
        'reactor': 'Lead-cooled Fast Reactor',
        'technology_readiness': 64,
        'safety_score': 82,
        'capital_cost_usd_kw': 6000,
        'waste_reduction': 80,
        'fuel_efficiency': 84,
        'grid_flexibility': 66,
        'deployment_year': 2037,
        'local_supply_chain': 45,
        'regulatory_complexity': 72,
        'public_acceptance': 57,
    },
    {
        'reactor': 'Supercritical Water Reactor',
        'technology_readiness': 71,
        'safety_score': 74,
        'capital_cost_usd_kw': 5200,
        'waste_reduction': 58,
        'fuel_efficiency': 70,
        'grid_flexibility': 76,
        'deployment_year': 2035,
        'local_supply_chain': 52,
        'regulatory_complexity': 64,
        'public_acceptance': 59,
    },
]


DEFAULT_ENERGY_DEMAND = [
    {'year': 2020, 'demand_twh': 242, 'peak_load_gw': 42.1, 'population_million': 270.2},
    {'year': 2021, 'demand_twh': 257, 'peak_load_gw': 44.4, 'population_million': 272.7},
    {'year': 2022, 'demand_twh': 274, 'peak_load_gw': 47.0, 'population_million': 275.5},
    {'year': 2023, 'demand_twh': 290, 'peak_load_gw': 49.7, 'population_million': 278.7},
    {'year': 2024, 'demand_twh': 306, 'peak_load_gw': 52.6, 'population_million': 281.6},
]


class DDDMDataStore:
    """Penyimpanan JSON sederhana untuk dataset analitik di folder instance."""

    def __init__(self, instance_path, project_id=None):
        self.instance_path = Path(instance_path)
        self.project_id = project_id
        self.store_path = self.instance_path / (
            f'dddm_store_project_{project_id}.json' if project_id is not None else 'dddm_store.json'
        )
        self.instance_path.mkdir(parents=True, exist_ok=True)

    def load(self):
        if not self.store_path.exists():
            return self._default_store()

        try:
            with self.store_path.open('r', encoding='utf-8') as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError):
            data = self._default_store()

        data.setdefault('reactor_data', deepcopy(DEFAULT_REACTOR_DATA) if self.project_id is None else [])
        data.setdefault('energy_demand', deepcopy(DEFAULT_ENERGY_DEMAND))
        data.setdefault('sources', [])
        data.setdefault('last_updated', datetime.utcnow().isoformat(timespec='seconds'))
        return data

    def save(self, data):
        data['last_updated'] = datetime.utcnow().isoformat(timespec='seconds')
        with self.store_path.open('w', encoding='utf-8') as handle:
            json.dump(data, handle, indent=2)
        return data

    def reset(self):
        data = self._default_store()
        return self.save(data)

    def append_rows(self, dataset_name, rows, source_type, source_name):
        data = self.load()
        cleaned_rows = DataPipeline.clean_rows(rows)
        if not cleaned_rows:
            return data

        data.setdefault(dataset_name, [])
        existing_rows = data[dataset_name]
        merged_rows, merge_stats = DataPipeline.merge_rows(existing_rows, cleaned_rows, dataset_name)
        data[dataset_name] = merged_rows

        data['sources'].append(DataSourceRecord(
            source_type=source_type,
            source_name=source_name,
            row_count=len(cleaned_rows),
            columns=sorted({key for row in cleaned_rows for key in row.keys()}),
        ).__dict__)
        data['last_updated'] = datetime.utcnow().isoformat(timespec='seconds')
        return self.save(data)

    @staticmethod
    def get_dataset_unique_keys(dataset_name):
        if dataset_name == 'reactor_data':
            return ['reactor', 'alternative', 'technology', 'project_id']
        if dataset_name == 'energy_demand':
            return ['year']
        return []

    @staticmethod
    def merge_rows(existing_rows, new_rows, dataset_name):
        unique_keys = DataPipeline.get_dataset_unique_keys(dataset_name)
        merged = [dict(row) for row in existing_rows]
        lookup = {}

        for index, row in enumerate(merged):
            key = DataPipeline._row_key(row, unique_keys)
            if key is not None:
                lookup[key] = index

        added = 0
        updated = 0

        for row in new_rows:
            key = DataPipeline._row_key(row, unique_keys)
            if key is not None and key in lookup:
                target = merged[lookup[key]]
                for column, value in row.items():
                    if value is not None:
                        target[column] = value
                updated += 1
            else:
                merged.append(dict(row))
                if key is not None:
                    lookup[key] = len(merged) - 1
                added += 1

        return merged, {'added': added, 'updated': updated}

    @staticmethod
    def _row_key(row, unique_keys):
        for key in unique_keys:
            value = row.get(key)
            if value not in (None, ''):
                return str(value).strip().lower()
        return None

    def _default_store(self):
        reactor_rows = deepcopy(DEFAULT_REACTOR_DATA) if self.project_id is None else []
        source_name = (
            'Dataset awal Gen IV dan kebutuhan energi Indonesia'
            if self.project_id is None
            else f'Dataset DDDM khusus proyek {self.project_id}'
        )
        return {
            'reactor_data': reactor_rows,
            'energy_demand': deepcopy(DEFAULT_ENERGY_DEMAND),
            'sources': [
                DataSourceRecord(
                    source_type='sample' if self.project_id is None else 'project',
                    source_name=source_name,
                    row_count=len(reactor_rows) + len(DEFAULT_ENERGY_DEMAND),
                    columns=['reactor', 'year', 'demand_twh'],
                ).__dict__
            ],
            'last_updated': datetime.utcnow().isoformat(timespec='seconds'),
        }


class DataPipeline:
    """Import, cleaning, integration, dan normalisasi data."""

    AUTO_REFRESH_INTERVAL_HOURS = 24
    NUMERIC_COLUMNS = {
        'technology_readiness', 'safety_score', 'capital_cost_usd_kw', 'waste_reduction',
        'fuel_efficiency', 'grid_flexibility', 'deployment_year', 'local_supply_chain',
        'regulatory_complexity', 'public_acceptance', 'year', 'demand_twh', 'peak_load_gw',
        'population_million', 'capacity_gw', 'nuclear_capacity_gw', 'target_capacity_gw'
    }

    OPEN_SOURCE_ENDPOINTS = [
        {
            'name': 'Our World in Data (energy demand)',
            'url': 'https://raw.githubusercontent.com/owid/energy-data/master/owid-energy-data.csv',
            'kind': 'csv'
        },
        {
            'name': 'World Bank (population)',
            'url': 'https://api.worldbank.org/v2/country/IDN/indicator/SP.POP.TOTL?format=json&per_page=20',
            'kind': 'json'
        },
        {
            'name': 'World Bank (electricity access)',
            'url': 'https://api.worldbank.org/v2/country/IDN/indicator/EG.ELC.ACCS.ZS?format=json&per_page=20',
            'kind': 'json'
        },
    ]

    @staticmethod
    def read_csv(file_storage):
        raw_bytes = file_storage.read()
        for encoding in ('utf-8-sig', 'utf-8', 'latin-1', 'cp1252'):
            try:
                content = raw_bytes.decode(encoding)
            except (UnicodeDecodeError, LookupError):
                continue
            try:
                return list(csv.DictReader(StringIO(content)))
            except csv.Error as exc:
                raise ValueError(f'CSV parse error with encoding {encoding}: {exc}') from exc
        raise ValueError('Unable to decode CSV file. Pastikan file CSV menggunakan encoding UTF-8 atau Latin-1.')

    @staticmethod
    def should_refresh(data):
        last_updated = data.get('last_updated')
        if not last_updated:
            return True
        try:
            last_dt = datetime.fromisoformat(last_updated)
        except (TypeError, ValueError):
            return True
        return datetime.utcnow() - last_dt >= timedelta(hours=DataPipeline.AUTO_REFRESH_INTERVAL_HOURS)

    @staticmethod
    def fetch_remote_json(url):
        try:
            with urllib.request.urlopen(url, timeout=15) as response:
                return json.loads(response.read().decode('utf-8'))
        except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError, TimeoutError):
            return []

    @staticmethod
    def fetch_remote_csv(url):
        try:
            with urllib.request.urlopen(url, timeout=15) as response:
                content = response.read().decode('utf-8-sig')
                return list(csv.DictReader(StringIO(content)))
        except (urllib.error.URLError, urllib.error.HTTPError, UnicodeDecodeError):
            return []

    @staticmethod
    def read_excel(file_storage):
        temp_path = None
        try:
            temp_path = Path(os.environ.get('TEMP', '.')) / f'dddm_{datetime.utcnow().timestamp()}.xlsx'
            file_storage.save(temp_path)
            return DataPipeline._read_xlsx(temp_path)
        finally:
            if temp_path and temp_path.exists():
                temp_path.unlink()

    @staticmethod
    def read_api(url):
        with urllib.request.urlopen(url, timeout=10) as response:
            payload = response.read().decode('utf-8')
        data = json.loads(payload)
        if isinstance(data, dict):
            for value in data.values():
                if isinstance(value, list):
                    return value
            return [data]
        return data if isinstance(data, list) else []

    @staticmethod
    def read_database(sqlite_path, query):
        connection = sqlite3.connect(sqlite_path)
        connection.row_factory = sqlite3.Row
        try:
            rows = connection.execute(query).fetchall()
            return [dict(row) for row in rows]
        finally:
            connection.close()

    @staticmethod
    def clean_rows(rows):
        cleaned = []
        seen = set()
        for row in rows:
            normalized = {}
            for key, value in row.items():
                clean_key = str(key).strip().lower().replace(' ', '_')
                if value is None:
                    clean_value = None
                elif isinstance(value, str):
                    clean_value = value.strip()
                    if clean_value == '':
                        clean_value = None
                else:
                    clean_value = value

                if clean_key in DataPipeline.NUMERIC_COLUMNS and clean_value is not None:
                    clean_value = DataPipeline.to_float(clean_value)
                normalized[clean_key] = clean_value

            identity = json.dumps(normalized, sort_keys=True, default=str)
            if identity not in seen and any(value is not None for value in normalized.values()):
                cleaned.append(normalized)
                seen.add(identity)
        return cleaned

    @staticmethod
    def enrich_open_energy_data(data):
        rows = data.get('energy_demand', [])
        if rows:
            return data

        default_rows = deepcopy(DEFAULT_ENERGY_DEMAND)
        data['energy_demand'] = default_rows
        return data

    @staticmethod
    def refresh_from_open_sources(data):
        refreshed = deepcopy(data)
        refreshed.setdefault('sources', [])

        # Attempt to pull external open datasets for energy demand and indicators.
        energy_rows = DataPipeline.fetch_remote_csv(DataPipeline.OPEN_SOURCE_ENDPOINTS[0]['url'])
        energy_rows = [
            row for row in energy_rows
            if str(row.get('country', '')).strip().lower() == 'indonesia'
            and row.get('year') and row.get('electricity_demand')
        ]
        if energy_rows:
            cleaned = DataPipeline.clean_rows([
                {
                    'year': row.get('year'),
                    'demand_twh': row.get('electricity_demand') or row.get('electricity_demand_twh') or row.get('electricity_demand_twh_')
                }
                for row in energy_rows
            ])
            if cleaned:
                refreshed['energy_demand'] = sorted(
                    cleaned,
                    key=lambda item: int(item.get('year', 0))
                )
                refreshed['sources'].append({
                    'source_type': 'api',
                    'source_name': DataPipeline.OPEN_SOURCE_ENDPOINTS[0]['name'],
                    'row_count': len(cleaned),
                    'columns': ['year', 'demand_twh'],
                    'imported_at': datetime.utcnow().isoformat(timespec='seconds')
                })

        # Fetch world bank indicators for high-level planning context.
        for config in DataPipeline.OPEN_SOURCE_ENDPOINTS[1:]:
            payload = DataPipeline.fetch_remote_json(config['url'])
            if not payload:
                continue
            if isinstance(payload, list) and len(payload) > 1 and isinstance(payload[1], list):
                rows = payload[1]
                cleaned = DataPipeline.clean_rows(rows)
                if cleaned:
                    refreshed['sources'].append({
                        'source_type': 'api',
                        'source_name': config['name'],
                        'row_count': len(cleaned),
                        'columns': list(cleaned[0].keys()),
                        'imported_at': datetime.utcnow().isoformat(timespec='seconds')
                    })

        if not refreshed.get('reactor_data'):
            refreshed['reactor_data'] = deepcopy(DEFAULT_REACTOR_DATA)
        if not refreshed.get('energy_demand'):
            refreshed['energy_demand'] = deepcopy(DEFAULT_ENERGY_DEMAND)
        refreshed['last_updated'] = datetime.utcnow().isoformat(timespec='seconds')
        return refreshed

    @staticmethod
    def integrate_reactor_rows(rows):
        by_reactor = {}
        for row in rows:
            name = row.get('reactor') or row.get('alternative') or row.get('technology')
            if not name:
                continue
            current = by_reactor.setdefault(str(name), {'reactor': str(name)})
            for key, value in row.items():
                if key in {'reactor', 'alternative', 'technology'}:
                    continue
                if value is not None:
                    current[key] = value
        return list(by_reactor.values())

    @staticmethod
    def normalize_rows(rows, benefit_columns, cost_columns):
        normalized = []
        if not rows:
            return normalized

        columns = list(benefit_columns) + list(cost_columns)
        ranges = {}
        for column in columns:
            values = [DataPipeline.to_float(row.get(column)) for row in rows if row.get(column) is not None]
            values = [value for value in values if value is not None]
            if values:
                ranges[column] = (min(values), max(values))

        for row in rows:
            item = dict(row)
            item['normalized'] = {}
            for column in columns:
                value = DataPipeline.to_float(row.get(column))
                low, high = ranges.get(column, (0, 0))
                if value is None or high == low:
                    score = 0.5
                elif column in cost_columns:
                    score = (high - value) / (high - low)
                else:
                    score = (value - low) / (high - low)
                item['normalized'][column] = round(max(0.0, min(1.0, score)), 4)
            normalized.append(item)
        return normalized

    @staticmethod
    def to_float(value):
        try:
            return float(str(value).replace(',', '.'))
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _read_xlsx(path):
        namespace = {'x': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
        with zipfile.ZipFile(path) as archive:
            shared_strings = []
            if 'xl/sharedStrings.xml' in archive.namelist():
                root = ElementTree.fromstring(archive.read('xl/sharedStrings.xml'))
                for item in root.findall('.//x:si', namespace):
                    shared_strings.append(''.join(node.text or '' for node in item.findall('.//x:t', namespace)))

            sheet_name = next((name for name in archive.namelist() if name.startswith('xl/worksheets/sheet')), None)
            if not sheet_name:
                return []
            sheet = ElementTree.fromstring(archive.read(sheet_name))

        table = []
        for row in sheet.findall('.//x:row', namespace):
            values = []
            for cell in row.findall('x:c', namespace):
                cell_type = cell.attrib.get('t')
                raw = cell.find('x:v', namespace)
                if raw is None:
                    values.append('')
                elif cell_type == 's':
                    values.append(shared_strings[int(raw.text)])
                else:
                    values.append(raw.text)
            table.append(values)

        if not table:
            return []
        headers = [str(header).strip() for header in table[0]]
        return [dict(zip(headers, values)) for values in table[1:]]
