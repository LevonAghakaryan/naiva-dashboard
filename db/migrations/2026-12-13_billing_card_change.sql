-- «Փոխել քարտը»: a small check payment (refunded at once) that saves a new card for the monthly charges.
ALTER TABLE payments MODIFY kind ENUM('initial', 'renewal', 'card_change') NOT NULL;
