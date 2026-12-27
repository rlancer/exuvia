-- The projects that are suspected malware, with the reason. No address, on purpose: nobody should land there from here.
-- key: repo
select repo, stars, strftime(created_at at time zone 'UTC', '%Y-%m-%d') as created, suspected as reason
from catalogue
where suspected is not null and contains(suspected, 'file-installer.cc')
order by created desc, stars desc, repo
