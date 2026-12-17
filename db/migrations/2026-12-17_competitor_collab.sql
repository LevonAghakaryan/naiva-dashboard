-- Collab posts of competitors: Instagram doesn't tell us which posts are collabs, the user marks them and
-- may type the likes / comments seen in the app and the collaborators' usernames ("a,b").
-- Kept apart from likes / comments, which every sync overwrites.
ALTER TABLE competitor_posts
  ADD COLUMN is_collab       BOOLEAN NOT NULL DEFAULT 0 AFTER views,
  ADD COLUMN manual_likes    INT UNSIGNED NULL AFTER is_collab,
  ADD COLUMN manual_comments INT UNSIGNED NULL AFTER manual_likes,
  ADD COLUMN collab_with     VARCHAR(255) NULL AFTER manual_comments;
