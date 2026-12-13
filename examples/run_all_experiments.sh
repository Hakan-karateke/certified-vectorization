#!/usr/bin/env bash
# Makaledeki bütün ikon deneylerini sırayla koşar (yerel çözünürlük, sürüm 3.0).
# Depo kökünden çalıştırın:  bash examples/run_all_experiments.sh [işçi sayısı]
# Her aşama kendi günlüğünü .tmp/exp30/ altına yazar; bir aşama hata verirse
# zincir sonraki aşamayla devam eder. Toplam süre 12 işçiyle yaklaşık 14 saattir.
set -u
PY=.venv/Scripts/python.exe
W=${1:-12}
D=examples/icon_dataset
M=$D/manifest.json
S=$D/sample200.json
POTRACE=.tmp/potrace/potrace-1.16.win64/potrace.exe
LOG=.tmp/exp30
mkdir -p $LOG

stage() { echo "$(date '+%F %T') $1" | tee -a $LOG/progress.log; }

stage "1 optimality_gap"
$PY examples/optimality_gap.py $M $D/optimality_gap_3.0 --workers $W > $LOG/gap.log 2>&1

stage "2 contact icon list"
$PY -c "
import json
r = json.load(open('$D/optimality_gap_3.0/results.json', encoding='utf-8'))['results']
ids = sorted({x['id'] for x in r if x['midpoint'].get('contact_points', 0) > 0})
json.dump({'ids': ids}, open('$D/contact_icons_3.0.json', 'w'), indent=1)
print(len(ids), 'icons with contacts')
" > $LOG/contacts.log 2>&1

stage "3 pipeline sweep"
IDS=$($PY -c "import json;print(' '.join(json.load(open('$S',encoding='utf-8'))['ids']))")
$PY -m certified_vectorization.stress $M output/icons-3.0 --workers 8 --timeout 2400 --ids $IDS > $LOG/sweep.log 2>&1
$PY examples/summarize_sweep.py output/icons-3.0/cases $D/pipeline_sweep_3.0 > $LOG/sweep_summary.log 2>&1

stage "4 line_arc_optimum"
$PY examples/line_arc_optimum.py $M $D/line_arc_optimum_3.0 --ids-file $S --workers $W > $LOG/arcs.log 2>&1

stage "5 potrace comparison"
$PY examples/compare_potrace.py $M $POTRACE $D/potrace_comparison_3.0 --workers $W > $LOG/potrace.log 2>&1

stage "6 potrace certification"
$PY examples/certify_potrace.py $M $POTRACE $D/potrace_certified_3.0 --workers $W > $LOG/potrace_cert.log 2>&1

stage "7 line-arc sensitivity and smoothing"
$PY examples/line_arc_sensitivity.py arcs $M $D/line_arc_sensitivity_3.0 --ids-file $S --limit 80 --workers $W > $LOG/sens_arcs.log 2>&1

stage "8 clearance sensitivity"
$PY examples/line_arc_sensitivity.py clearance $M $D/clearance_contacts_3.0 --ids-file $D/contact_icons_3.0.json --workers $W > $LOG/clear_contacts.log 2>&1
$PY examples/line_arc_sensitivity.py clearance $M $D/clearance_sample_3.0 --ids-file $S --workers $W > $LOG/clear_sample.log 2>&1

stage "9 scan degradation"
$PY examples/scan_degradation.py scan $M $D/scan_degradation_3.0 --ids-file $S --limit 100 --workers $W > $LOG/scan.log 2>&1

stage "10 resampling topology"
$PY examples/scan_degradation.py resample $M $D/resampling_topology_3.0 --workers $W > $LOG/resample.log 2>&1

stage "11 compiled kernel"
$PY examples/compiled_kernel/compare.py examples/compiled_kernel/results_3.0 > $LOG/kernel.log 2>&1

stage "12 machine drawings: dataset, benchmark, Potrace QA"
C=examples/cad_drawings
FREECAD=.tmp/freecad/FreeCAD_1.1.4-Windows-x86_64-py311/bin/freecadcmd.exe
$PY $C/prepare_dataset.py > $LOG/drawings_prepare.log 2>&1
$PY examples/cad_benchmark.py drawings $C/manifest.json $POTRACE $C/results --workers 6 > $LOG/drawings.log 2>&1
$PY examples/potrace_qa_drawings.py $C/manifest.json $POTRACE $C/potrace_qa.json > $LOG/drawings_potrace.log 2>&1
$PY examples/potrace_sweep_drawings.py $C/manifest.json $POTRACE $C/potrace_sweep.json > $LOG/drawings_sweep.log 2>&1

stage "13 contact resolution (merge and split edits) and edit evaluation"
$PY $C/resolve_contacts.py > $LOG/resolve.log 2>&1
$PY $C/edit_evaluation.py > $LOG/edit_eval.log 2>&1
$PY examples/cad_benchmark.py drawings $C/manifest_resolved.json - $C/results_resolved --workers 6 > $LOG/resolved.log 2>&1
$PY examples/cad_benchmark.py drawings $C/manifest_split.json - $C/results_split --workers 6 > $LOG/split.log 2>&1
$PY examples/potrace_sweep_drawings.py $C/manifest_resolved.json $POTRACE $C/potrace_sweep_resolved.json > $LOG/resolved_sweep.log 2>&1
CV_TWO_PIECES=1 $PY examples/cad_benchmark.py drawings $C/manifest.json - $C/results_two --workers 6 > $LOG/two.log 2>&1
CV_TWO_PIECES=1 $PY examples/cad_benchmark.py drawings $C/manifest_resolved.json - $C/results_resolved_two --workers 6 > $LOG/resolved_two.log 2>&1

stage "14 drawing sensitivity: preprocessing, clearance, node limit"
$PY $C/preprocessing_sensitivity.py > $LOG/preprocessing.log 2>&1
CV_CLEARANCE=0.15 $PY examples/cad_benchmark.py drawings $C/manifest.json - $C/results_clearance015 --workers 6 > $LOG/c015.log 2>&1
CV_CLEARANCE=0.5 $PY examples/cad_benchmark.py drawings $C/manifest.json - $C/results_clearance050 --workers 6 > $LOG/c050.log 2>&1
CV_SEARCH_LIMIT=1000 $PY examples/cad_benchmark.py drawings $C/manifest.json - $C/results_limit1000 --workers 6 --ids-file $C/gap_ids.json > $LOG/l1000.log 2>&1
CV_SEARCH_LIMIT=3000 $PY examples/cad_benchmark.py drawings $C/manifest.json - $C/results_limit3000 --workers 6 --ids-file $C/gap_ids.json > $LOG/l3000.log 2>&1

stage "15 baselines, filter checks, timing, FreeCAD import"
$PY examples/greedy_line_arc.py $C/manifest.json $C/results_greedy > $LOG/greedy.log 2>&1
$PY examples/filter_validation.py $M $C/manifest.json examples/filter_validation.json > $LOG/filter.log 2>&1
$PY examples/filter_validation_long.py $C/manifest.json examples/filter_validation_long.json > $LOG/filter_long.log 2>&1
$PY examples/timing_repeats.py $C/manifest.json $C/timing_repeats.json > $LOG/timing.log 2>&1
$PY examples/parallel_speedup.py $C/manifest.json $C/speedup.json > $LOG/speedup.log 2>&1
$PY examples/freecad_dxf_check.py $C/results_resolved/dxf $FREECAD $C/results_resolved/freecad.json > $LOG/freecad.log 2>&1

stage "16 synthetic parts with known geometry"
$PY examples/synthetic_parts.py examples/synthetic_parts/results.json 3 > $LOG/synthetic.log 2>&1

stage "17 tables of the CAD manuscript"
$PY examples/cad_tables.py $C submission_cad/manuscript/tables > $LOG/tables.log 2>&1
$PY examples/cad_tables.py $C submission_cad/manuscript/tables --timing >> $LOG/tables.log 2>&1
$PY examples/cad_tables.py $C submission_cad/manuscript/tables --potrace >> $LOG/tables.log 2>&1

stage "done"
