#!/usr/bin/env bash
#
# Run native FreeSurfer recon-all for all BIDS T1w scans.
#
# Default:
#   2 subjects simultaneously
#   4 OpenMP threads per subject
#
# The script prints an estimated remaining time after each completed subject.
#
# Run:
#   bash code/run_recon_all_cohort_parallel.sh
#
# Optional:
#   MAX_JOBS=2 OPENMP_THREADS=4 bash code/run_recon_all_cohort_parallel.sh
#

# -------------------------------------------------------------------------
# Paths and settings
# -------------------------------------------------------------------------

PROJECT_ROOT="$HOME/OnDevice/Preprocessing/Romania3T_BIDS_Project"
BIDS_DIR="$PROJECT_ROOT/bids"
FS_SUBJECTS_DIR="$PROJECT_ROOT/derivatives/freesurfer"
LOG_DIR="$PROJECT_ROOT/logs/freesurfer"

FREESURFER_HOME="/Applications/freesurfer/8.2.0"

# Conservative setting for your Mac Studio.
MAX_JOBS="${MAX_JOBS:-2}"
OPENMP_THREADS="${OPENMP_THREADS:-4}"

# -------------------------------------------------------------------------
# FreeSurfer environment
# -------------------------------------------------------------------------

if [[ ! -f "$FREESURFER_HOME/SetUpFreeSurfer.sh" ]]; then
    echo "ERROR: FreeSurfer setup file not found:"
    echo "  $FREESURFER_HOME/SetUpFreeSurfer.sh"
    exit 1
fi

# Do not enable strict Bash options before sourcing FreeSurfer.
source "$FREESURFER_HOME/SetUpFreeSurfer.sh"

export SUBJECTS_DIR="$FS_SUBJECTS_DIR"

mkdir -p "$SUBJECTS_DIR"
mkdir -p "$LOG_DIR"

SUMMARY_FILE="$LOG_DIR/recon_all_parallel_summary.tsv"
TIMES_FILE="$LOG_DIR/recon_all_completed_times.tsv"
LOCK_DIR="$LOG_DIR/.recon_all_summary_lock"
T1W_LIST_FILE="$LOG_DIR/t1w_files.txt"

printf "subject_id\tinput_t1w\tstatus\telapsed_seconds\tlog_file\n" \
    > "$SUMMARY_FILE"

printf "subject_id\telapsed_seconds\n" \
    > "$TIMES_FILE"

# -------------------------------------------------------------------------
# Helpers
# -------------------------------------------------------------------------

format_seconds() {
    local total_seconds="$1"
    local hours
    local minutes
    local seconds

    hours=$((total_seconds / 3600))
    minutes=$(((total_seconds % 3600) / 60))
    seconds=$((total_seconds % 60))

    printf "%02dh:%02dm:%02ds" \
        "$hours" \
        "$minutes" \
        "$seconds"
}

acquire_lock() {
    while ! mkdir "$LOCK_DIR" 2>/dev/null; do
        sleep 1
    done
}

release_lock() {
    rmdir "$LOCK_DIR" 2>/dev/null || true
}

write_progress_update() {
    local subject_id="$1"
    local input_file="$2"
    local status="$3"
    local elapsed_seconds="$4"
    local log_file="$5"

    local completed_count
    local remaining_count
    local average_seconds
    local estimated_seconds
    local elapsed_text
    local estimate_text

    acquire_lock

    printf "%s\t%s\t%s\t%s\t%s\n" \
        "$subject_id" \
        "$input_file" \
        "$status" \
        "$elapsed_seconds" \
        "$log_file" \
        >> "$SUMMARY_FILE"

    if [[ "$status" == "COMPLETED" ]]; then
        printf "%s\t%s\n" \
            "$subject_id" \
            "$elapsed_seconds" \
            >> "$TIMES_FILE"
    fi

    completed_count="$(
        awk -F '\t' '
            NR > 1 && ($3 == "COMPLETED" || $3 == "SKIPPED_ALREADY_DONE") {
                count += 1
            }
            END {
                print count + 0
            }
        ' "$SUMMARY_FILE"
    )"

    remaining_count=$((TOTAL_JOBS - completed_count))

    average_seconds="$(
        awk -F '\t' '
            NR > 1 {
                sum += $2
                count += 1
            }
            END {
                if (count > 0) {
                    print int(sum / count)
                } else {
                    print 0
                }
            }
        ' "$TIMES_FILE"
    )"

    if [[ "$average_seconds" -gt 0 ]]; then
        estimated_seconds=$(
            awk -v average="$average_seconds" \
                -v remaining="$remaining_count" \
                -v jobs="$MAX_JOBS" '
                    BEGIN {
                        print int((average * remaining) / jobs)
                    }
                '
        )
    else
        estimated_seconds=0
    fi

    elapsed_text="$(format_seconds "$elapsed_seconds")"
    estimate_text="$(format_seconds "$estimated_seconds")"

    echo
    echo "------------------------------------------------------------"
    echo "Finished:            $subject_id"
    echo "Status:              $status"
    echo "This subject took:   $elapsed_text"
    echo "Progress:            $completed_count / $TOTAL_JOBS"
    echo "Remaining scans:     $remaining_count"

    if [[ "$average_seconds" -gt 0 && "$remaining_count" -gt 0 ]]; then
        echo "Estimated remaining: ~$estimate_text"
    fi

    echo "------------------------------------------------------------"
    echo

    release_lock
}

# -------------------------------------------------------------------------
# Worker
# -------------------------------------------------------------------------

run_one_subject() {
    local t1w_file="$1"

    local anat_dir
    local session_dir
    local subject_dir
    local subject_label
    local session_label
    local fs_subject_id
    local log_file
    local done_file
    local start_time
    local end_time
    local elapsed_seconds

    anat_dir="$(dirname "$t1w_file")"
    session_dir="$(dirname "$anat_dir")"
    subject_dir="$(dirname "$session_dir")"

    subject_label="$(basename "$subject_dir")"
    session_label="$(basename "$session_dir")"

    fs_subject_id="${subject_label#sub-}_${session_label}"

    log_file="$LOG_DIR/${fs_subject_id}_recon-all.log"
    done_file="$SUBJECTS_DIR/$fs_subject_id/scripts/recon-all.done"

    if [[ -f "$done_file" ]]; then
        echo "Skipping completed subject: $fs_subject_id"

        write_progress_update \
            "$fs_subject_id" \
            "$t1w_file" \
            "SKIPPED_ALREADY_DONE" \
            "0" \
            "$log_file"

        return 0
    fi

    echo "Starting: $fs_subject_id"

    start_time="$(date +%s)"

    if recon-all \
        -i "$t1w_file" \
        -s "$fs_subject_id" \
        -all \
        -parallel \
        -openmp "$OPENMP_THREADS" \
        > "$log_file" 2>&1
    then
        end_time="$(date +%s)"
        elapsed_seconds=$((end_time - start_time))

        write_progress_update \
            "$fs_subject_id" \
            "$t1w_file" \
            "COMPLETED" \
            "$elapsed_seconds" \
            "$log_file"

        return 0
    fi

    end_time="$(date +%s)"
    elapsed_seconds=$((end_time - start_time))

    echo "FAILED: $fs_subject_id"
    echo "Check log: $log_file"

    write_progress_update \
        "$fs_subject_id" \
        "$t1w_file" \
        "FAILED" \
        "$elapsed_seconds" \
        "$log_file"

    return 1
}

export -f format_seconds
export -f acquire_lock
export -f release_lock
export -f write_progress_update
export -f run_one_subject

export LOG_DIR
export SUBJECTS_DIR
export SUMMARY_FILE
export TIMES_FILE
export LOCK_DIR
export MAX_JOBS
export OPENMP_THREADS

# -------------------------------------------------------------------------
# Discover BIDS T1w images
# macOS Bash 3.2 compatible: no mapfile.
# -------------------------------------------------------------------------

find "$BIDS_DIR" \
    -type f \
    \( -name "*_T1w.nii.gz" -o -name "*_T1w.nii" \) \
    | sort \
    > "$T1W_LIST_FILE"

TOTAL_JOBS="$(wc -l < "$T1W_LIST_FILE" | tr -d ' ')"

export TOTAL_JOBS

if [[ "$TOTAL_JOBS" -eq 0 ]]; then
    echo "ERROR: No T1w files found under:"
    echo "  $BIDS_DIR"
    exit 1
fi

echo "============================================================"
echo "FreeSurfer cohort processing"
echo "T1w scans found:      $TOTAL_JOBS"
echo "Concurrent jobs:      $MAX_JOBS"
echo "OpenMP threads/job:   $OPENMP_THREADS"
echo "SUBJECTS_DIR:         $SUBJECTS_DIR"
echo "Logs:                 $LOG_DIR"
echo "============================================================"

# -------------------------------------------------------------------------
# Run two subjects at a time
# -------------------------------------------------------------------------

cat "$T1W_LIST_FILE" \
    | xargs -n 1 -P "$MAX_JOBS" bash -c 'run_one_subject "$1"' _

echo
echo "============================================================"
echo "FreeSurfer cohort run finished."
echo "Summary:"
echo "  $SUMMARY_FILE"
echo "Completion durations:"
echo "  $TIMES_FILE"
echo "============================================================"