"""Shared SQL episode views, also exercised with synthetic fixtures."""


def create_episode_views(execute,source='logbook',prefix=''):
    import re
    original_execute=execute
    def execute(sql):
        sql=re.sub(r'\blogbook\b',source,sql)
        if prefix:
            sql=re.sub(r'\b(transitions|transition_runs|paired_runs|episodes)\b',lambda m:prefix+m[1],sql)
        return original_execute(sql)
    execute('''CREATE VIEW transitions AS SELECT instant,local_day,month,systeem,tag_code,tag_dubbel,zone,object,
        melding,message_hash,klasse,richting,prioklasse,system_code,object_key,edge,source_file,file_row_number,
        lag(edge) OVER w previous_edge,lead(edge) OVER w next_edge,
        lead(instant) OVER w next_instant,lead(source_file) OVER w next_file,
        lead(file_row_number) OVER w next_row
        FROM logbook WHERE edge<>0 AND object_key IS NOT NULL
        WINDOW w AS(PARTITION BY object_key,tag_dubbel,message_hash,klasse ORDER BY instant,source_file,file_row_number)''')
    execute('''CREATE VIEW transition_runs AS WITH x AS (
        SELECT *,sum(CASE WHEN previous_edge IS NULL OR previous_edge<>edge THEN 1 ELSE 0 END) OVER
        (PARTITION BY object_key,tag_dubbel,message_hash,klasse ORDER BY instant,source_file,file_row_number) run_id
        FROM transitions)
        SELECT object_key,tag_dubbel,message_hash,klasse,run_id,first(edge ORDER BY instant,file_row_number) edge,
            first(instant ORDER BY instant,file_row_number) first_instant,last(instant ORDER BY instant,file_row_number) last_instant,
            first(source_file ORDER BY instant,file_row_number) first_file,last(source_file ORDER BY instant,file_row_number) last_file,
            first(file_row_number ORDER BY instant,file_row_number) first_row,last(file_row_number ORDER BY instant,file_row_number) last_row,
            first(systeem) systeem,first(tag_code) tag_code,first(zone) zone,first(object) object,
            first(melding) melding,first(prioklasse) prioklasse,first(system_code) system_code,count(*) run_rows
        FROM x GROUP BY 1,2,3,4,5''')
    execute('''CREATE VIEW paired_runs AS SELECT *,lead(first_instant) OVER w end_instant,
        lead(first_file) OVER w end_file,lead(first_row) OVER w end_row
        FROM transition_runs WINDOW w AS(PARTITION BY object_key,tag_dubbel,message_hash,klasse ORDER BY run_id)''')
    execute('''CREATE VIEW episodes AS
        SELECT 'R1' rule,object_key,tag_dubbel,message_hash,klasse,systeem,tag_code,zone,object,melding,prioklasse,system_code,
            first_instant start_utc,end_instant end_utc,first_file start_source_file,first_row start_file_row_number,
            end_file end_source_file,end_row end_file_row_number,false duplicate_closed
        FROM paired_runs WHERE edge=1
        UNION ALL SELECT 'R3',object_key,tag_dubbel,message_hash,klasse,systeem,tag_code,zone,object,melding,prioklasse,system_code,
            last_instant,end_instant,last_file,last_row,end_file,end_row,false FROM paired_runs WHERE edge=1
        UNION ALL SELECT 'R2',object_key,tag_dubbel,message_hash,klasse,systeem,tag_code,zone,object,melding,prioklasse,system_code,
            instant,next_instant,source_file,file_row_number,next_file,next_row,coalesce(next_edge=1,false)
            FROM transitions WHERE edge=1''')
