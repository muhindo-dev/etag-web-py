we are going to rebuild and imrve the kpi settings for
http://localhost:5173/monitoring

we are going to have it as follows. 
- for any farm that we need to track, we must set the kpi settings for that farm.
- we must have a check for each kpi if we need to track it or not, and if we do, we have to set its relevant indicators and thresholds.
- for farms that we track, every midnight, a snapshot of the kpi values will be taken and stored in the database for historical analysis. this will be an inidpendent record saved that shows each and every result for each kpi for that farm. this will allow us to track the performance of the farm over time and identify any trends or issues that may arise.
- there will be also another record that we shall be creating called resolve issue. this will be keeping info for a resolution of a secific issue and also set the date when the tracker should start tracking the next issue. this will allow us to have a clear record of when an issue was resolved and when we should start tracking the next issue for that farm.
- now make sure we are able to track the following KPIs for each farm:
  - SANITARY EVENTS;-
    - track_abortion_events: Yes/No
        - track_abortion_events_period: (int in days)
        - track_abortion_events_minimum_count: (int)
        - track_abortion_events_is_good: (Yes/No/Neutral)
    - track_disease_events: Yes/No
        - track_disease_events_period: (int in days)
        - track_disease_events_minimum_count: (int)
        - track_disease_events_is_good: (Yes/No/Neutral)
    - track_treatment_events: Yes/No
        - track_treatment_events_period: (int in days)
        - track_treatment_events_minimum_count: (int)
        - track_treatment_events_is_good: (Yes/No/Neutral)
    - track_mortality_events: Yes/No
        - track_mortality_events_period: (int in days)
        - track_mortality_events_minimum_count: (int)
        - track_mortality_events_is_good: (Yes/No/Neutral)
  - track_vaccination_events: Yes/No
        - track_vaccination_events_period: (int in days)
        - track_vaccination_events_minimum_count: (int)
        - track_vaccination_events_is_good: (Yes/No/Neutral)
  - track_rollcall_events: Yes/No
        - track_rollcall_events_period: (int in days)
        - track_rollcall_events_minimum_count: (int)
        - track_rollcall_events_is_good: (Yes/No/Neutral)
  - PRODUCTION EVENTS;-
    - track_milk_production_events: Yes/No
        - track_milk_production_events_period: (int in days)
        - track_milk_production_events_minimum_count: (int)
        - track_milk_production_events_is_good: (Yes/No/Neutral)
    - track_weighing_events: Yes/No
        - track_weighing_events_period: (int in days)
        - track_weighing_events_minimum_count: (int)
        - track_weighing_events_is_good: (Yes/No/Neutral)
    - track_calving_events: Yes/No
        - track_calving_events_period: (int in days)
        - track_calving_events_minimum_count: (int)
        - track_calving_events_is_good: (Yes/No/Neutral)
    - track_new_animal_events: Yes/No
        - track_new_animal_events_period: (int in days)
        - track_new_animal_events_minimum_count: (int)
        - track_new_animal_events_is_good: (Yes/No/Neutral)
    - track_minimum_event_of_animal_in_period: Yes/No
        - track_minimum_event_of_animal_in_period_period: (int in days)
        - track_minimum_event_of_animal_in_period_minimum_count: (int)
        - track_minimum_event_of_animal_in_period_is_good: (Yes/No/Neutral)
    .
- now document each and every KPI with its relevant indicators and thresholds in a clear and concise manner. this documentation should be easily accessible to all stakeholders involved in the monitoring process. it should include the following information for each KPI:
  - a brief description of the KPI and its importance in monitoring the farm's performance.
  - the specific indicators that will be tracked for that KPI, along with their definitions and how they will be measured.
  - the thresholds that will be set for each indicator, along with an explanation of what constitutes a good, neutral, or bad result for that indicator.
  - any additional notes or considerations that may be relevant for understanding and interpreting the KPI results.
  - go through our whole source code and databse and understand how each and every event type is kept and tracked, and make sure that we are able to extract the relevant data for each KPI from our existing data sources. this may involve creating new queries or modifying existing ones to ensure that we are capturing all the necessary information for each KPI.
  - ajust monitoring table so it can accommodate the new KPIs and their relevant indicators and thresholds. this may involve adding new columns to the table or creating new tables to store the KPI settings for each farm. make sure that the database schema is designed in a way that allows for easy retrieval and analysis of the KPI data over time.
  - create an md file with how you are going to implement each and every point mentioned above, including the steps you will take to implement the new KPI settings, the changes you will make to the database schema, and how you will ensure that the KPI data is accurately captured and stored for historical analysis. this documentation should serve as a guide for the implementation process and should be easily accessible to all stakeholders involved in the project.
- each task should have a clear and concise description of what needs to be done, along with any relevant details or considerations that may be important for completing the task successfully. this will help ensure that everyone involved in the project has a clear understanding of their responsibilities and can work together effectively to achieve the desired outcomes. and it should have status pending, in progress, or completed to track the progress of each task and ensure that we are on track to meet our goals.
- finally, we will need to implement a system for regularly reviewing and updating the KPI settings as needed. this may involve setting up regular meetings or check-ins with stakeholders to discuss the performance of the farm and identify any areas where the KPI settings may need to be adjusted. it may also involve analyzing the historical KPI data to identify trends or patterns that may indicate a need for changes to the KPI settings. by regularly reviewing and updating the KPI settings, we can ensure that they remain relevant and effective in monitoring the performance of the farm over time.

.

now, i want you to understand this very clearly.
- we need to have two type of results for each;
    - one is the actual check if the number of expected events were actually created in a specified period of time set. this must be kept so we can use it to track the data quality of our data sources and also to have a clear record of the performance of the farm over time. unless this is true, then the next result will be meaningless and we will not be able to trust the data we are using to monitor the farm's performance.
    - the second result is the actual KPI result which is based on the first result and the thresholds we have set for each indicator. this will allow us to determine whether the farm is performing well or if there are any issues that need to be addressed. by keeping both of these results i.e based on type of event effect (good/neutral/bad). this also must be kept so we can have a clear record of the performance of the farm over time and identify any trends or issues that may arise. this will allow us to make informed decisions about how to improve the performance of the farm and ensure that it is operating at its best.
- when we started wiht the idea, we did not make this clear. there fore you must adjust the database schema and the logic of how we are tracking the KPIs to ensure that we are keeping both of these results for each KPI. this may involve creating new tables or modifying existing ones to accommodate the new data that we need to store. it may also involve adjusting the logic of how we are calculating the KPI results to ensure that we are taking into account both the actual check of the number of expected events and the thresholds that we have set for each indicator. by making these adjustments, we can ensure that we are accurately tracking the performance of the farm and making informed decisions based on reliable data.
- meaning each card will be showing 3 results;
    - data quality result (based on the actual check of the number of expected events)
    - kpi result (based on the thresholds we have set for each indicator)
    - a combined result that takes into account both the data quality result and the kpi result
- do this very carefully and very creatively to ensure that we are able to effectively communicate the performance of the farm and any issues that may arise. this may involve using visualizations or other design elements to make the information more accessible and easier to understand for stakeholders who may not be familiar with the technical details of the KPIs. by presenting the information in a clear and engaging way, we can help ensure that stakeholders are able to make informed decisions about how to improve the performance of the farm and address any issues that may arise.

- now we need to introduce point based system for both kpi and data quality results. for each KPI, will have a point value assigned to it based on its importance in monitoring the farm's performance. the scale will be 1 to 10. if pass, a + is eanred, if neutral, a 0 is earned, and if fail, a - is earned.  for example, if a KPI is assigned a point value of 5 and it passes, it will earn a +5. if it is neutral, it will earn a 0, and if it fails, it will earn a -5. this point system will allow us to quantify the performance of the farm in a more granular way and provide a clear indication of how well the farm is performing in each area. by using this point system, we can also easily compare the performance of different farms or track the performance of a single farm over time to identify trends or areas for improvement.
- now i want you to think very crearively and see how you are going to add the point system to our existing KPI tracking system. this may involve adjusting the way we calculate the KPI results to take into account the point values assigned to each KPI, as well as the data quality results. we may also need to adjust the way we present the KPI results to stakeholders to include the point values and provide a clear indication of how well the farm is performing in each area. by integrating the point system into our existing KPI tracking system, we can provide a more comprehensive and nuanced view of the farm's performance and help stakeholders make more informed decisions about how to improve it.
- for each kpi, create relevant default value that will be in db and in form unless changed by the user. this will ensure that we have a baseline for each KPI and can easily track any changes or improvements over time. the default values should be based on industry standards or best practices for monitoring farm performance, and should be clearly documented in our documentation for each KPI. by providing default values, we can also help ensure that stakeholders have a clear starting point for setting their KPI thresholds and can make informed decisions about how to adjust them based on their specific farm conditions and goals.
- when done, include in logic, db, and analysis the ability to track the performance of the farm over time based on the point system. this may involve creating new queries or modifying existing ones to calculate the total points earned for each KPI and the overall performance of the farm. we may also need to create new visualizations or reports to present this information in a clear and accessible way for stakeholders. by tracking the performance of the farm over time based on the point system, we can identify trends or areas for improvement and make informed decisions about how to enhance the performance of the farm.

- now, i want you to bring something new, the resolve logic. the resolve logic should allow the user to mark any "KPI Indicator" in a "Snapshot" as resolved and set a custom score that updates the real score for either data or kpi. for any issue marked as resolved, the next re-genration of snapshot should not particlulary change that very resolved issue unless it is set that change resloved issue in the manual form modal that shows up when user try to regenerate the snaprtop. when issue is marked as resolved, the stats in bakgound should be updated accordingly in order to get the right overall score for the farm. this will allow us to have a clear record of when an issue was resolved and how it impacted the overall performance of the farm. by implementing the resolve logic, we can provide stakeholders with a more accurate and up-to-date view of the farm's performance and help them make informed decisions about how to address any issues that may arise.
now, carefully think and plan how you are going to implement the resolve logic in our existing KPI tracking system. this may involve creating new database tables or modifying existing ones to store the resolved status and custom scores for each KPI indicator. we may also need to adjust the logic of how we calculate the overall performance of the farm to take into account the resolved issues and their impact on the scores. additionally, we may need to create new user interface elements to allow users to mark issues as resolved and set custom scores, as well as to display the resolved status and its impact on the overall performance of the farm. by carefully planning and implementing the resolve logic, we can enhance our KPI tracking system and provide stakeholders with a more accurate and actionable view of the farm's performance.
add necessary table fieds .. logic, interfaces, and documentation to support the resolve logic and ensure that it is seamlessly integrated into our existing KPI tracking system. this may involve creating new API endpoints or modifying existing ones to allow for the updating of resolved statuses and custom scores, as well as adjusting the way we calculate and present the overall performance of the farm to take into account the resolved issues. by thoroughly integrating the resolve logic into our KPI tracking system, we can provide stakeholders with a more comprehensive and accurate view of the farm's performance and help them make more informed decisions about how to improve it.


.

Now, I want you to make a final version for python and its freend. then creatively plan and push the update to the online version of the vps and into right folder. 

## Final Version (Python + Frontend) and VPS Deployment Plan

### Release Scope (Final)
- Backend (Python/Flask): dual-result KPI logic, points system, snapshot persistence, resolve/unresolve support, resolutions API.
- Frontend (React): monitoring setup updates, snapshot and resolution workflows, redesigned monitoring pages, updated sidebar navigation.
- Database: monitoring schema supports data-quality result, KPI result, combined result, points, and resolution overrides.

### Verification Checklist
- [completed] Run monitoring backend tests:
    - `/Applications/MAMP/htdocs/etag-web-py/.venv/bin/python -m unittest tests.test_monitoring_controller tests.test_monitoring_integration`
- [completed] Build frontend:
    - `cd dashboard/ui && npm run build`
- [completed] Confirm no editor errors for changed monitoring files.

### Deployment Tasks (VPS)
- [pending] Confirm VPS target details:
    - SSH user and host
    - deployment directory (for example: `/var/www/etag-web-py`)
    - process manager (systemd or pm2)
- [pending] Push code to remote branch used by VPS deploy pipeline.
- [pending] SSH to VPS and pull latest code into the correct folder.
- [pending] Install/update dependencies:
    - Python: `pip install -r requirements.txt`
    - Frontend: `cd dashboard/ui && npm ci && npm run build`
- [pending] Run DB migrations for monitoring updates.
- [pending] Restart backend service and verify health endpoints.
- [pending] Run smoke checks on:
    - `/api/monitoring/*`
    - `/monitoring`, `/monitoring/snapshots`, `/monitoring/resolutions`, `/monitoring/live`

### Creative Rollout Strategy (Safe Production)
- Stage 1: Deploy backend first (logic + API), keep previous UI cached fallback.
- Stage 2: Deploy frontend assets, validate monitoring pages.
- Stage 3: Run one manual monitoring snapshot generation for 1 farm and validate ledger + resolve flow.
- Stage 4: Enable midnight schedule and monitor first 24h snapshot/alerts.

### Rollback Plan
- Keep previous git commit hash and previous frontend build folder on VPS.
- If regression occurs:
    - `git checkout <previous_commit>`
    - restore previous `dashboard/ui/build`
    - restart service

### Ownership and Status Tracking
- Finalize code quality and tests: [completed]
- Build artifacts validation: [completed]
- VPS deployment execution: [pending]
- Post-deploy monitoring and review: [pending]